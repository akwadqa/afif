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

import frappe
from frappe import _
from frappe.integrations.utils import make_request
from frappe.utils import add_to_date, flt, get_url, now_datetime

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


def _settings():
	return frappe.get_single("Dibsy Settings")


def _post(path, payload):
	settings = _settings()
	return make_request(
		method="POST",
		url=f"{settings.get_base_url()}{path}",
		headers=settings.get_headers(),
		json=payload,
	)


def _get(path):
	settings = _settings()
	return make_request(
		method="GET",
		url=f"{settings.get_base_url()}{path}",
		headers=settings.get_headers(),
	)


def _require_enabled(settings):
	if not int(settings.is_enabled or 0):
		frappe.throw(_("Dibsy payment gateway is disabled. Enable it in Dibsy Settings."))


def _redirect_url(settings, donation):
	success_url = (settings.success_url or "").strip()
	if not success_url:
		frappe.throw(_("Missing Success Redirect URL in Dibsy Settings."))
	return f"{success_url}?ref={donation.reference_id}"


def _payment_payload(settings, donation):
	"""The fields every Dibsy payment for a Donation carries, one-off or recurring."""
	amount = flt(donation.amount)
	organization = settings.get_organization()
	program_title = frappe.db.get_value("Donation Program", donation.donation_program, "title") or donation.donation_program
	project_title = frappe.db.get_value("Donation Project", donation.donation_project, "title") or donation.donation_project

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
			message=json.dumps(res, indent=2, default=str),
			title="Dibsy create payment: missing id/checkout",
		)
		frappe.throw(_("Dibsy did not return a valid checkout link."))

	donation.db_set("gateway_transaction_id", payment_id, commit=True)

	return {"payment_url": checkout_url, "gateway_transaction_id": payment_id}


def fetch_payment(payment_id):
	return _get(f"/payments/{payment_id}")


def map_status(dibsy_status):
	"""The Donation status for a Dibsy payment status, or None when it must not change the donation."""
	return STATUS_MAP.get((dibsy_status or "").strip().lower())


def _failure_reason(payment):
	details = payment.get("details")
	details = details if isinstance(details, dict) else {}
	code = details.get("failureReason")
	message = details.get("failureMessage")
	if code and message:
		return f"{code}: {message}"
	return code or message or payment.get("status") or _("Payment failed")


def _apply_status(donation_name, payment):
	"""
	Write a Dibsy payment's status onto its Donation. The row is locked first, so a webhook,
	its retries and the reconciliation job can't credit the project twice for one payment.
	"""
	donation = frappe.get_doc("Donation", donation_name, for_update=True)
	if donation.payment_status == "Paid":
		# Already finalized - never re-credit or downgrade a completed donation.
		return donation

	dibsy_status = payment.get("status")
	mapped = map_status(dibsy_status)
	if not mapped:
		frappe.log_error(
			title=f"Dibsy status '{dibsy_status}' not applied to {donation.name}",
			message=json.dumps(payment, indent=2, default=str),
		)
		return donation

	donation.payment_status = mapped
	donation.gateway_transaction_id = payment.get("id") or donation.gateway_transaction_id
	donation.payment_method = payment.get("method") or donation.payment_method

	if mapped == "Paid":
		donation.paid_at = now_datetime()
	elif mapped == "Failed":
		donation.failure_reason = _failure_reason(payment)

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
	payload = frappe.request.get_json(silent=True) or {}
	payment_id = payload.get("id")
	if not payment_id or payload.get("resource", "payment") != "payment":
		return "OK"

	donation_name = frappe.db.get_value("Donation", {"gateway_transaction_id": payment_id}, "name")
	if not donation_name:
		frappe.log_error(title="Dibsy webhook: Donation not found", message=payment_id)
		return "OK"

	try:
		_apply_status(donation_name, fetch_payment(payment_id))
	except Exception:
		frappe.log_error(title=f"Dibsy webhook failed for {donation_name}", message=frappe.get_traceback())
		raise

	return "OK"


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
