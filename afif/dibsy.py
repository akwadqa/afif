# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

"""
Dibsy payment gateway integration for the donation flow.

Per Dibsy's official docs (dibsy.dev/docs/overview/webhooks), webhook
notifications carry no signature header - Dibsy's own documented security
model is: (1) requests originate from a fixed IP (54.254.52.196), and (2) the
receiver is expected to re-verify by fetching the payment status
server-to-server before trusting it. We do (2) via fetch_payment() below,
which is sufficient since a forged webhook body alone cannot mark a donation
as paid - only our own authenticated GET to Dibsy can do that.
"""

import json
import re

import frappe
import requests
from frappe import _
from frappe.integrations.utils import make_request
from frappe.utils import add_to_date, flt, get_url, now_datetime

from afif.api.response import gen_response

# Statuses from Dibsy's "Status changes" page. Refunds and unknown statuses are left out on
# purpose: they must not change a donation automatically (finance handles refunds in Dibsy).
STATUS_MAP = {
	"paid": "Paid",
	"succeeded": "Paid",
	"completed": "Paid",
	# Paid out to the bank, after succeeded: still paid if the succeeded webhook was lost
	"settled": "Paid",
	"failed": "Failed",
	"declined": "Failed",
	"canceled": "Failed",
	"cancelled": "Failed",
	"expired": "Failed",
	"open": "Pending",
	"pending": "Pending",
	"authorized": "Pending",
	"on hold": "Pending",
}

# The webhook is open to guests and its id goes into a database filter and a Dibsy URL, so only a plain
# id is accepted: a list would act as a filter operator, and "/../" would fetch a different payment
PAYMENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,140}")


# A card token can charge the donor's card, and it is in the URL of a void and may be in a payment
CARD_TOKEN_IN_LOG = re.compile(r"""(card-tokens/|["']cardToken["']:\s*["'])[^\s"'/?]+""")


def without_card_token(text):
	"""Text for the Error Log, with any card token masked."""
	return CARD_TOKEN_IN_LOG.sub(r"\1***", text)


def _log_text(answer):
	return without_card_token(json.dumps(answer, indent=2, default=str))


def _settings():
	return frappe.get_single("Dibsy Settings")


def _post(path, payload):
	"""
	Not make_request, which logs a failed request with its variables: the payload has the card token.
	"""
	settings = _settings()
	response = requests.post(
		f"{settings.get_base_url()}{path}", headers=settings.get_headers(), json=payload, timeout=30
	)
	response.raise_for_status()
	return response.json()


def _get(path):
	settings = _settings()
	return make_request(
		method="GET",
		url=f"{settings.get_base_url()}{path}",
		headers=settings.get_headers(),
	)


def _delete(path):
	"""
	DELETE answers 204 with no body, which make_request can't parse, so the response is returned
	as it is for the caller to check.
	"""
	settings = _settings()
	return requests.delete(f"{settings.get_base_url()}{path}", headers=settings.get_headers(), timeout=30)


def _require_enabled(settings):
	if not int(settings.is_enabled or 0):
		frappe.throw(_("Dibsy payment gateway is disabled. Enable it in Dibsy Settings."))


def _success_url(settings):
	success_url = (settings.success_url or "").strip()
	if not success_url:
		frappe.throw(_("Missing Success Redirect URL in Dibsy Settings."))
	return success_url


def _redirect_url(settings, donation):
	return f"{_success_url(settings)}?ref={donation.reference_id}"


def _payment_payload(settings, donation):
	"""The fields every Dibsy payment for a Donation carries, one-off or recurring."""
	amount = flt(donation.amount)
	organization = settings.get_organization()
	program_title = (
		frappe.db.get_value("Donation Program", donation.donation_program, "title")
		or donation.donation_program
	)
	project_title = (
		frappe.db.get_value("Donation Project", donation.donation_project, "title")
		or donation.donation_project
	)

	return {
		"amount": {
			"value": f"{amount:.2f}",
			"currency": settings.get_currency(),
		},
		"description": f"{organization} - {program_title} - {project_title} - {donation.reference_id}",
		"redirectUrl": _redirect_url(settings, donation),
		"webhookUrl": get_url("/api/method/afif.dibsy.dibsy_webhook"),
		"metadata": {
			"paymentReference": donation.reference_id,
			"donation": donation.name,
			"organization": organization,
			"organizationAr": settings.get_organization_ar(),
			"organizationFull": settings.get_organization_full_ar(),
			"licenseNumber": settings.get_license_number(),
			"category": donation.donation_program,
			"categoryLabel": program_title,
			"project": donation.donation_project,
			"projectLabel": project_title,
			"donorName": donation.donor_name,
			"contactNumber": donation.donor_mobile,
			"email": donation.donor_email or "",
			"lang": frappe.local.lang or "ar",
			"eventType": settings.get_event_type(),
			"donationType": "online",
		},
	}


def _checkout_url(payment):
	return ((payment.get("_links") or {}).get("checkout") or {}).get("href") or ""


def create_payment(donation):
	"""
	Create a Dibsy checkout payment for a Donation, store the gateway
	transaction id on it, and return the checkout URL the donor should be
	redirected to.
	"""
	settings = _settings()
	_require_enabled(settings)
	payload = _payment_payload(settings, donation)

	try:
		res = _post("/payments", payload)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Dibsy create payment failed")
		frappe.throw(_("Unable to start payment with Dibsy. Please try again shortly."))

	payment_id = res.get("id")
	checkout_url = _checkout_url(res)

	if not payment_id or not checkout_url:
		frappe.log_error(
			message=_log_text(res),
			title="Dibsy create payment: missing id/checkout",
		)
		frappe.throw(_("Dibsy did not return a valid checkout link."))

	donation.db_set("gateway_transaction_id", payment_id, commit=True)

	return {"payment_url": checkout_url, "gateway_transaction_id": payment_id}


class RecurringChargeError(frappe.ValidationError):
	"""Dibsy refused to create a recurring charge, so no money moved."""


class ChargeNotAllowedError(frappe.ValidationError):
	"""The subscription can't be charged as it is now. Nothing was sent to Dibsy."""


class DibsyUnreachableError(frappe.ValidationError):
	"""Dibsy gave no usable answer, so a payment may or may not exist."""


class DibsyAccountError(frappe.ValidationError):
	"""Our Dibsy settings or account are at fault, so no subscription can be charged until it is fixed."""


class DibsyAccountRefusedError(DibsyAccountError):
	"""Dibsy refused a charge because of our account. Its Donation is Failed, which alerts admin."""


def _require_ready(settings):
	"""Check the settings a charge needs before its Donation exists, so a mistake there leaves none behind."""
	try:
		_require_enabled(settings)
		settings.get_base_url()
		settings.get_secret_key()
		_success_url(settings)
	except frappe.ValidationError as exc:
		raise DibsyAccountError(str(exc)) from exc


def create_customer(subscription):
	"""Create the Dibsy customer that owns the subscription's card token, and store its id."""
	payload = {
		"name": subscription.donor_name,
		"email": subscription.donor_email,
		"metadata": {"recurringDonation": subscription.name},
	}
	if subscription.donor_mobile:
		payload["phone"] = subscription.donor_mobile

	try:
		res = _post("/customers", payload)
	except Exception:
		frappe.log_error(
			title=f"Dibsy create customer failed for {subscription.name}", message=frappe.get_traceback()
		)
		frappe.throw(_("Unable to start payment with Dibsy. Please try again shortly."))

	customer_id = res.get("id")
	if not customer_id:
		frappe.log_error(
			title=f"Dibsy create customer: missing id for {subscription.name}",
			message=_log_text(res),
		)
		frappe.throw(_("Unable to start payment with Dibsy. Please try again shortly."))

	subscription.db_set("dibsy_customer_id", customer_id)
	return customer_id


def _api_error_details(exc):
	"""Dibsy's error body ({status, title, details, fieldName}) as one line for admins."""
	try:
		body = exc.response.json()
	except Exception:
		return str(exc)
	parts = [body.get("title"), body.get("details")]
	if body.get("fieldName"):
		parts.append(f"field: {body['fieldName']}")
	return ": ".join(str(p) for p in parts if p) or str(exc)


def _status_code(exc):
	return getattr(getattr(exc, "response", None), "status_code", None) or 0


def _is_account_error(exc):
	"""Our key, permissions or rate limit: nothing to do with this charge, and the next would fail too."""
	return _status_code(exc) in (401, 403, 429)


def _is_refusal(exc):
	"""Whether Dibsy refused the request, so no payment exists. A 408 is a timeout: it may exist."""
	status = _status_code(exc)
	return 400 <= status < 500 and status != 408


def charge_recurring(subscription, still_due=None):
	"""
	Charge a subscription's card token on demand: create its Donation, ask Dibsy for the payment,
	and apply the status Dibsy answers with at once ("Always branch on status after every charge").

	Returns {donation, reference_id, status, checkout_url}. The checkout URL is set when Dibsy
	answers "open": the first charge (3-D Secure validates the token) or a step-up on a later one.

	`still_due` gets the subscription once it is locked and says whether to go on: another charge may
	have been paid since the caller decided to charge.
	"""
	settings = _settings()
	_require_ready(settings)

	# Locked until commit, so two clicks (or a click and the scheduler) can't both charge
	subscription = frappe.get_doc("Recurring Donation", subscription.name, for_update=True)
	# A locking read sees charges committed by a request that held the lock before us
	charges = [
		row[0]
		for row in frappe.db.get_values(
			"Donation", {"recurring_donation": subscription.name}, ["payment_status"], for_update=True
		)
	]
	if "Pending" in charges:
		frappe.throw(
			_("This recurring donation already has a charge waiting for its result."), ChargeNotAllowedError
		)
	if subscription.status == "Pending Setup" and charges:
		frappe.throw(
			_("The first charge of this recurring donation did not succeed, so it can't be charged."),
			ChargeNotAllowedError,
		)
	if subscription.status not in ("Pending Setup", "Active"):
		frappe.throw(_("Only an active recurring donation can be charged."), ChargeNotAllowedError)
	if still_due and not still_due(subscription):
		frappe.throw(_("This recurring donation has already been charged."), ChargeNotAllowedError)

	card_token = subscription.get_password("card_token", raise_exception=False)
	if not (subscription.dibsy_customer_id and card_token):
		frappe.throw(_("This recurring donation has no Dibsy customer or card token."))

	donation = frappe.get_doc(
		{
			"doctype": "Donation",
			"donation_project": subscription.donation_project,
			"amount": subscription.amount,
			"donation_frequency": subscription.frequency,
			"sequence_type": "recurring",
			"recurring_donation": subscription.name,
			"is_anonymous": subscription.is_anonymous,
			"donor_name": subscription.donor_name,
			"donor_mobile": subscription.donor_mobile,
			"donor_email": subscription.donor_email,
		}
	).insert(ignore_permissions=True)
	# The Donation must exist before Dibsy can send a webhook about it
	frappe.db.commit()
	# Locked again until Dibsy answers, so a cancellation either comes first and stops this charge, or
	# waits and sees its result. The Donation goes first, as in a webhook, so the two can't deadlock.
	donation = frappe.get_doc("Donation", donation.name, for_update=True)
	subscription = frappe.get_doc("Recurring Donation", subscription.name, for_update=True)
	if subscription.status not in ("Pending Setup", "Active"):
		donation.db_set(
			{"payment_status": "Failed", "failure_reason": "Cancelled before the charge was sent"},
			commit=True,
		)
		frappe.throw(_("Only an active recurring donation can be charged."), ChargeNotAllowedError)

	payload = _payment_payload(settings, donation)
	payload["method"] = "creditcard"
	payload["sequenceType"] = "recurring"
	payload["customerId"] = subscription.dibsy_customer_id
	payload["cardToken"] = card_token
	payload["metadata"]["recurringDonation"] = subscription.name

	try:
		res = _post("/payments", payload)
	except Exception as exc:
		frappe.log_error(
			title=f"Dibsy recurring charge failed for {donation.name}", message=frappe.get_traceback()
		)
		if _is_refusal(exc):
			# Dibsy refused the request: no payment exists, so the charge is final
			_apply_status(
				donation.name,
				{
					"status": "failed",
					"details": {
						"failureReason": "account_error" if _is_account_error(exc) else "api_error",
						"failureMessage": _api_error_details(exc),
					},
				},
			)
			if _is_account_error(exc):
				_throw_account_refused()
			frappe.throw(
				_("The card could not be charged. Please try again with another card."), RecurringChargeError
			)
		# Timeout or Dibsy error: the payment may exist, so the Donation stays Pending and blocks further
		# charges until the webhook brings the payment id, or an admin settles it (daily alert)
		frappe.throw(_("Unable to reach Dibsy. Please try again shortly."), DibsyUnreachableError)

	payment_id = res.get("id")
	if not payment_id:
		frappe.log_error(
			title=f"Dibsy recurring charge: missing id for {donation.name}",
			message=_log_text(res),
		)
		frappe.throw(_("Dibsy did not return a valid payment."), DibsyUnreachableError)

	donation.db_set("gateway_transaction_id", payment_id, commit=True)
	status = (res.get("status") or "").strip().lower()
	checkout_url = _checkout_url(res) if status == "open" else ""
	if status != "open":
		_apply_status(donation.name, res)
	if _failure_details(res).get("failureReason") == "ip_not_permitted":
		_throw_account_refused()

	return {
		"donation": donation.name,
		"reference_id": donation.reference_id,
		"status": status,
		"checkout_url": checkout_url,
		"redirect_url": payload["redirectUrl"],
	}


def _throw_account_refused():
	frappe.throw(_("Unable to start payment with Dibsy. Please try again shortly."), DibsyAccountRefusedError)


def list_card_tokens(customer_id):
	return _get(f"/customers/{customer_id}/card-tokens").get("cardTokens") or []


def void_card_token(subscription):
	"""
	Delete the subscription's card token at Dibsy, which "immediately prevents any further recurring
	charges". Returns True once the token is gone (204, or 404 when it was already deleted), False
	when there is no token to void; raises on any other answer.
	"""
	card_token = subscription.get_password("card_token", raise_exception=False)
	if not card_token:
		return False
	if not subscription.dibsy_customer_id:
		# Never attached to a customer, so Dibsy lets it lapse after 15 minutes
		return True
	res = _delete(f"/customers/{subscription.dibsy_customer_id}/card-tokens/{card_token}")
	if res.status_code == 404:
		return True
	res.raise_for_status()
	return True


def fetch_payment(payment_id):
	return _get(f"/payments/{payment_id}")


def map_status(dibsy_status):
	"""The Donation status for a Dibsy payment status, or None when it must not change the donation."""
	return STATUS_MAP.get((dibsy_status or "").strip().lower())


def _failure_details(payment):
	details = payment.get("details")
	return details if isinstance(details, dict) else {}


def _failure_reason(payment):
	details = _failure_details(payment)
	code = details.get("failureReason")
	message = details.get("failureMessage")
	if code and message:
		return f"{code}: {message}"
	return code or message or payment.get("status") or _("Payment failed")


def _is_payment_id(value):
	return isinstance(value, str) and bool(PAYMENT_ID_PATTERN.fullmatch(value))


def _payment_donation(payment):
	"""The Donation name we sent to Dibsy in the payment's metadata, or None."""
	metadata = payment.get("metadata")
	return metadata.get("donation") if isinstance(metadata, dict) else None


def _belongs_to(payment, donation):
	"""Whether this is the payment created for this Donation, so another payment can't decide its status."""
	payment_id = payment.get("id")
	if payment_id and payment_id != donation.gateway_transaction_id:
		return False
	return _payment_donation(payment) in (None, donation.name)


def _claim_payment(payment_id, payment):
	"""
	Find the Donation of a payment whose id we never received, because the answer to our create request
	was lost, by the Donation name we sent in its metadata. Stores the id on it and returns its name.
	"""
	name = _payment_donation(payment)
	if not name or not frappe.db.exists("Donation", name):
		return None
	donation = frappe.get_doc("Donation", name, for_update=True)
	if donation.gateway_transaction_id not in (None, "", payment_id):
		return None
	donation.db_set("gateway_transaction_id", payment_id)
	return donation.name


def _apply_status(donation_name, payment):
	"""
	Write a Dibsy payment's status onto its Donation. The row is locked first, so a webhook,
	its retries and the reconciliation job can't credit the project twice for one payment.
	"""
	donation = frappe.get_doc("Donation", donation_name, for_update=True)
	if donation.payment_status == "Paid":
		# Already finalized - never re-credit or downgrade a completed donation.
		return donation

	if not _belongs_to(payment, donation):
		frappe.log_error(
			title=f"Dibsy payment does not belong to {donation.name}",
			message=_log_text(payment),
		)
		return donation

	dibsy_status = payment.get("status")
	mapped = map_status(dibsy_status)
	if not mapped:
		frappe.log_error(
			title=f"Dibsy status '{dibsy_status}' not applied to {donation.name}",
			message=_log_text(payment),
		)
		return donation

	donation.payment_status = mapped
	donation.gateway_transaction_id = payment.get("id") or donation.gateway_transaction_id
	donation.payment_method = payment.get("method") or donation.payment_method

	if mapped == "Paid":
		donation.paid_at = now_datetime()
	elif mapped == "Failed":
		donation.failure_reason = _failure_reason(payment)
		# Kept apart from the message, for the retry rules of recurring charges
		donation.failure_code = _failure_details(payment).get("failureReason")

	donation.save(ignore_permissions=True)
	frappe.db.commit()
	return donation


@frappe.whitelist(allow_guest=True)
def dibsy_webhook():
	"""
	Dibsy calls this when a payment's status changes. The webhook body is only
	used to identify which payment to look up - the actual status is re-fetched
	server-to-server from Dibsy before it is trusted and written onto the
	Donation, so a forged webhook body alone cannot mark a donation as paid.

	Dibsy retries any non-2xx answer for about 8.5 hours, so a failure we might
	recover from (Dibsy unreachable, a save error) is re-raised instead of
	answered with OK. Requests a retry can't fix are acknowledged.
	"""
	payload = frappe.request.get_json(silent=True)
	if not isinstance(payload, dict) or payload.get("resource", "payment") != "payment":
		return "OK"
	payment_id = payload.get("id")
	if not _is_payment_id(payment_id):
		return "OK"

	donation_name = frappe.db.get_value("Donation", {"gateway_transaction_id": payment_id}, "name")
	try:
		payment = fetch_payment(payment_id)
		donation_name = donation_name or _claim_payment(payment_id, payment)
		if donation_name:
			_apply_status(donation_name, payment)
	except Exception as exc:
		if donation_name or _status_code(exc) != 404:
			frappe.log_error(
				title=f"Dibsy webhook failed for {donation_name or payment_id}",
				message=frappe.get_traceback(),
			)
			raise

	if not donation_name:
		frappe.log_error(title="Dibsy webhook: Donation not found", message=payment_id)
	return "OK"


@frappe.whitelist(methods=["POST"])
def link_payment(donation, payment_id):
	"""
	Desk's "Link Dibsy payment": settle a Donation whose payment id was never received, when its webhook
	was lost too. Dibsy must confirm that the payment was created for this Donation.
	"""
	frappe.only_for("System Manager")
	payment_id = (payment_id or "").strip()
	if not _is_payment_id(payment_id):
		frappe.throw(_("Please enter a valid Dibsy payment id."))
	try:
		payment = fetch_payment(payment_id)
	except Exception:
		frappe.log_error(title=f"Dibsy payment not fetched for {donation}", message=frappe.get_traceback())
		frappe.throw(_("Dibsy did not return this payment. Please check the id and try again."))

	if _payment_donation(payment) != donation or not _claim_payment(payment_id, payment):
		frappe.throw(_("This payment was not created for this donation."))
	status = _apply_status(donation, payment).payment_status
	gen_response(200, _("Payment linked: {0}").format(_(status)), {"payment_status": status})


def reconcile_pending_donations(dry_run=0, max_age_days=7, min_age_minutes=30, limit=100):
	"""
	Re-fetch Pending donations from Dibsy and apply their real status, to catch up on
	webhooks that were lost or gave up retrying. Runs hourly; with dry_run it changes
	nothing and returns what it would change, e.g. to inspect old stuck donations first.
	"""
	dry_run = frappe.utils.cint(dry_run)
	now = now_datetime()
	donations = frappe.get_all(
		"Donation",
		filters={
			"payment_status": "Pending",
			"gateway_transaction_id": ("is", "set"),
			"creation": (
				"between",
				[
					add_to_date(now, days=-frappe.utils.cint(max_age_days)),
					add_to_date(now, minutes=-frappe.utils.cint(min_age_minutes)),
				],
			),
		},
		fields=["name", "reference_id", "creation", "gateway_transaction_id"],
		order_by="creation asc",
		limit=frappe.utils.cint(limit),
	)

	summary = {"checked": len(donations), "result": {}, "errors": []}
	if dry_run:
		summary["rows"] = []

	for donation in donations:
		try:
			payment = fetch_payment(donation.gateway_transaction_id)
			result = map_status(payment.get("status")) or "Unchanged"
			if dry_run:
				summary["rows"].append(
					{
						"donation": donation.name,
						"reference_id": donation.reference_id,
						"created": str(donation.creation),
						"dibsy_status": payment.get("status"),
						"would_become": result,
					}
				)
			elif result not in ("Pending", "Unchanged"):
				# Only final statuses are written, so donations still open, or refunded ones that
				# finance reviews in Dibsy, aren't re-saved and re-logged every hour
				_apply_status(donation.name, payment)
		except Exception:  # noqa: BLE001 - one bad payment must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(
				title=f"Dibsy reconciliation failed for {donation.name}", message=frappe.get_traceback()
			)
			summary["errors"].append(donation.name)
			continue
		summary["result"][result] = summary["result"].get(result, 0) + 1

	return summary
