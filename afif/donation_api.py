# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit

from afif import dibsy, recurring
from afif.afif.doctype.donation_project.donation_project import get_open_project
from afif.afif.doctype.recurring_donation.recurring_donation import RECURRING_FREQUENCIES
from afif.api.response import gen_response
from afif.donation_order import get_program_positions, get_project_positions, sort_by_position


PROGRAM_TEXT_FIELDS = ("title", "intro")
PROJECT_TEXT_FIELDS = ("title", "quote", "body")
AMOUNT_TEXT_FIELDS = ("label",)


def localize(record, fields, lang):
	"""Resolve each text to the requested language and drop the Arabic columns from the payload.

	An empty Arabic value falls back to English, so a half-translated record never renders blank.
	"""
	for field in fields:
		arabic = record.pop(f"{field}_ar", None)
		if lang == "ar" and arabic:
			record[field] = arabic


def with_arabic(*fields):
	return [name for field in fields for name in (field, f"{field}_ar")]


def _normalize_lang(lang):
	return lang if lang in ("ar", "en") else "ar"


PROGRESS_FIELDS = ("required_amount", "donated_amount", "percentage")


def _apply_progress_visibility(project):
	# Projects with Show Progress off don't expose their funding figures at all
	if not project.get("show_progress"):
		for field in PROGRESS_FIELDS:
			project[field] = None


def _attach_amounts(projects, lang):
	# One query for every project's preset amounts, kept in table (idx) order
	names = [p["name"] for p in projects]
	if not names:
		return
	rows = frappe.get_all(
		"Donation Project Amount",
		filters={"parenttype": "Donation Project", "parentfield": "donation_amounts", "parent": ["in", names]},
		fields=["parent", "amount", *with_arabic("label")],
		order_by="idx asc",
		ignore_permissions=True,
	)
	amounts = {}
	for row in rows:
		amount = {"amount": row.amount, "label": row.label, "label_ar": row.label_ar}
		localize(amount, AMOUNT_TEXT_FIELDS, lang)
		amounts.setdefault(row.parent, []).append(amount)
	for project in projects:
		project["amounts"] = amounts.get(project["name"], [])


@frappe.whitelist(allow_guest=True)
def get_programs(lang=None):
	lang = _normalize_lang(lang)

	programs = frappe.get_all(
		"Donation Program",
		filters={"published": 1},
		fields=["name", *with_arabic("title", "intro")],
		order_by="creation desc",
		ignore_permissions=True,
	)
	for program in programs:
		localize(program, PROGRAM_TEXT_FIELDS, lang)
	positions = get_program_positions()
	return sort_by_position(programs, lambda p: positions.get(p["name"]))


@frappe.whitelist(allow_guest=True)
def get_projects(program, lang=None):
	lang = _normalize_lang(lang)

	if not frappe.db.exists("Donation Program", {"name": program, "published": 1}):
		frappe.throw(_("Donation Program not found"), frappe.DoesNotExistError)

	projects = frappe.get_all(
		"Donation Project",
		filters={"program": program, "published": 1},
		fields=[
			"name",
			*with_arabic("title", "quote", "body"),
			"status",
			"show_progress",
			"required_amount",
			"donated_amount",
			"percentage",
		],
		order_by="creation desc",
		ignore_permissions=True,
	)
	for project in projects:
		localize(project, PROJECT_TEXT_FIELDS, lang)
		_apply_progress_visibility(project)
	_attach_amounts(projects, lang)
	positions = get_project_positions([program])
	return sort_by_position(projects, lambda p: positions.get((program, p["name"])))


@frappe.whitelist(allow_guest=True)
def get_donation_landing(lang=None):
	lang = _normalize_lang(lang)

	programs = frappe.get_all(
		"Donation Program",
		filters={"published": 1},
		fields=["name", "slug", "icon", *with_arabic("title", "intro")],
		order_by="creation desc",
		ignore_permissions=True,
	)
	program_positions = get_program_positions()
	sort_by_position(programs, lambda p: program_positions.get(p["name"]))
	project_positions = get_project_positions([p["name"] for p in programs])

	for program in programs:
		projects = frappe.get_all(
			"Donation Project",
			filters={"program": program["name"], "published": 1},
			fields=[
				"name",
				"slug",
				*with_arabic("title"),
				"image",
				"location",
				"status",
				"show_progress",
				"required_amount",
				"donated_amount",
				"percentage",
			],
			order_by="creation desc",
			ignore_permissions=True,
		)
		for project in projects:
			localize(project, ("title",), lang)
			_apply_progress_visibility(project)
		sort_by_position(projects, lambda p, program=program: project_positions.get((program["name"], p["name"])))

		localize(program, PROGRAM_TEXT_FIELDS, lang)
		program["projects"] = projects

	_attach_amounts([p for program in programs for p in program["projects"]], lang)
	return programs


@frappe.whitelist(allow_guest=True)
def get_project_detail(project_name=None, lang=None, slug=None):
	# Project pages use the slug; links shared before slugs existed still carry the name
	lang = _normalize_lang(lang)

	filters = {"slug": slug} if slug else {"name": project_name}
	project = frappe.db.get_value(
		"Donation Project",
		{**filters, "published": 1},
		[
			"name",
			"slug",
			*with_arabic("title", "quote", "body"),
			"image",
			"location",
			"status",
			"show_progress",
			"required_amount",
			"donated_amount",
			"percentage",
			"program",
		],
		as_dict=True,
	)
	if not project:
		frappe.throw(_("Donation Project not found"), frappe.DoesNotExistError)

	program = frappe.db.get_value(
		"Donation Program",
		project.program,
		["slug", "icon", *with_arabic("title", "intro")],
		as_dict=True,
	)

	localize(project, PROJECT_TEXT_FIELDS, lang)
	localize(program, PROGRAM_TEXT_FIELDS, lang)
	project["program_title"] = program.title
	project["program_intro"] = program.intro
	project["program_icon"] = program.icon
	project["program_slug"] = program.slug
	_apply_progress_visibility(project)
	_attach_amounts([project], lang)

	return project


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=10, seconds=60 * 60)
def create_donation(
	donation_project,
	amount,
	donor_name=None,
	donor_mobile=None,
	donor_email=None,
	is_anonymous=0,
	frequency=None,
	card_token=None,
	consent=0,
	consent_text=None,
	lang=None,
):
	amount = frappe.utils.flt(amount)
	project = get_open_project(donation_project, amount)

	frequency = frequency or "One-Time"
	if frequency != "One-Time":
		return _create_recurring_donation(
			project,
			amount,
			frequency,
			donor_name=donor_name,
			donor_mobile=donor_mobile,
			donor_email=donor_email,
			is_anonymous=is_anonymous,
			card_token=card_token,
			consent=consent,
			consent_text=consent_text,
			lang=lang,
		)

	donation = frappe.get_doc({
		"doctype": "Donation",
		"donation_project": project.name,
		"amount": amount,
		# Donor-detail rules (required unless benefactor, mobile format) live in Donation.validate
		"is_anonymous": frappe.utils.cint(is_anonymous),
		"donor_name": donor_name,
		"donor_mobile": donor_mobile,
		"donor_email": donor_email,
	})
	donation.insert(ignore_permissions=True)
	frappe.db.commit()

	checkout = dibsy.create_payment(donation)

	return {
		"reference_id": donation.reference_id,
		"amount": donation.amount,
		"currency": donation.currency,
		"payment_url": checkout["payment_url"],
	}


def _create_recurring_donation(
	project, amount, frequency, *, card_token, consent, consent_text, lang=None, **donor
):
	"""
	Create the subscription and its Dibsy customer, then make the first charge in the same request,
	because a new card token is only valid for 15 minutes. The donor completes 3-D Secure on the
	returned URL; the subscription only becomes Active once that charge succeeds.
	"""
	if frequency not in RECURRING_FREQUENCIES:
		frappe.throw(_("Unsupported donation frequency"))
	if not frappe.get_single("Dibsy Settings").is_recurring_enabled():
		frappe.throw(_("Recurring donations are not available right now."))
	# Dibsy requires a name and an email for the customer that owns the card token
	if not (donor["donor_name"] or "").strip() or not (donor["donor_email"] or "").strip():
		frappe.throw(_("Please enter your name and email for a recurring donation."), frappe.MandatoryError)
	card_token = (card_token or "").strip()
	if not card_token:
		frappe.throw(_("Please enter your card details."), frappe.MandatoryError)
	consent_text = (consent_text or "").strip()
	if not frappe.utils.cint(consent) or not consent_text:
		frappe.throw(_("Please agree to the recurring charges to continue."), frappe.MandatoryError)

	subscription = frappe.get_doc(
		{
			"doctype": "Recurring Donation",
			"donation_project": project.name,
			"amount": amount,
			"frequency": frequency,
			"is_anonymous": frappe.utils.cint(donor["is_anonymous"]),
			"donor_name": donor["donor_name"],
			"donor_mobile": donor["donor_mobile"],
			"donor_email": donor["donor_email"],
			"card_token": card_token,
			"consent_at": frappe.utils.now_datetime(),
			"consent_ip": getattr(frappe.local, "request_ip", None),
			"consent_text": consent_text[:2000],
			# Reminders and receipts are sent later, outside any request, in the language of the signup
			"language": _normalize_lang(lang),
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()

	dibsy.create_customer(subscription)
	frappe.db.commit()

	charge = dibsy.charge_recurring(subscription)
	if charge["status"] == "open":
		payment_url = charge["checkout_url"]
	elif charge["status"] == "failed":
		frappe.throw(
			_("The card could not be charged. Please try again with another card."),
			dibsy.RecurringChargeError,
		)
	else:
		# Charged without 3-D Secure: the success page shows the result
		payment_url = charge["redirect_url"]

	return {
		"reference_id": charge["reference_id"],
		"amount": amount,
		"currency": subscription.currency,
		"payment_url": payment_url,
	}


@frappe.whitelist(allow_guest=True)
def get_recurring_config():
	"""Whether the donation form offers recurring donations, and the public key Dibsy.JS needs."""
	settings = frappe.get_single("Dibsy Settings")
	if not settings.is_recurring_enabled():
		return {"enabled": False}
	return {"enabled": True, "public_key": settings.get_public_key()}


@frappe.whitelist(allow_guest=True)
@rate_limit(limit=30, seconds=60 * 60)
def get_status(reference_id):
	donation = frappe.db.get_value(
		"Donation",
		{"reference_id": reference_id},
		["name", "payment_status", "amount", "currency", "donor_name"],
		as_dict=True,
	)
	if not donation:
		frappe.throw(_("Donation not found"), frappe.DoesNotExistError)

	return donation


def _subscription_by_token(manage_token):
	"""The subscription of a manage link, or None. Every miss looks the same, so tokens can't be probed."""
	manage_token = (manage_token or "").strip()
	if len(manage_token) != 32:
		return None
	name = frappe.db.get_value("Recurring Donation", {"manage_token": manage_token}, "name")
	return frappe.get_doc("Recurring Donation", name) if name else None


def _not_found():
	gen_response(404, _("Recurring donation not found"))


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=30, seconds=60 * 60)
def get_recurring(manage_token, lang=None):
	subscription = _subscription_by_token(manage_token)
	if not subscription:
		return _not_found()
	gen_response(200, "OK", recurring.manage_view(subscription, _normalize_lang(lang)))


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=10, seconds=60 * 60)
def cancel_recurring(manage_token, reason=None, lang=None):
	"""Cancel from the donor's manage page. Cancelling an ended subscription changes nothing."""
	subscription = _subscription_by_token(manage_token)
	if not subscription:
		return _not_found()
	reason = (reason or "").strip()[:500]
	cancel_reason = _("Cancelled by donor: {0}").format(reason) if reason else _("Cancelled by donor")
	subscription.cancel_subscription(cancel_reason)
	gen_response(200, "OK", recurring.manage_view(subscription, _normalize_lang(lang)))


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=5, seconds=60 * 60)
def pay_recurring(manage_token, lang=None):
	"""Complete a payment that needs the donor (an expired step-up), from their manage page."""
	subscription = _subscription_by_token(manage_token)
	if not subscription:
		return _not_found()
	lang = _normalize_lang(lang)
	try:
		payment_url = recurring.pay_now(subscription)
	except (recurring.PayRefused, dibsy.RecurringChargeError) as exc:
		# 402: the card was refused; 409: nothing can be charged now. The page shows the fresh state.
		frappe.clear_messages()
		status_code = 402 if isinstance(exc, dibsy.RecurringChargeError) else 409
		subscription.reload()
		return gen_response(status_code, str(exc), recurring.manage_view(subscription, lang))
	except (dibsy.DibsyUnreachableError, dibsy.DibsyAccountError) as exc:
		# The charge may exist, or can't be made until we fix our side: the page asks to come back later
		frappe.clear_messages()
		return gen_response(503, str(exc))
	except frappe.ValidationError as exc:
		# Something is wrong with this subscription, e.g. it has no card token: trying again won't help
		frappe.log_error(
			title=f"Payment from the manage page failed for {subscription.name}",
			message=dibsy.without_card_token(frappe.get_traceback()),
		)
		frappe.clear_messages()
		return gen_response(409, str(exc), recurring.manage_view(subscription, lang))
	gen_response(200, "OK", {"payment_url": payment_url})
