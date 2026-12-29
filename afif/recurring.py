# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

"""
Scheduling for recurring donations. Dibsy has no subscriptions: it charges a saved card token
only when we ask, so this module decides when each subscription is charged.
"""

import frappe
from frappe.utils import add_days, getdate

from afif import dibsy
from afif.afif.doctype.donation_project.donation_project import (
	AmountExceedsRemainingError,
	ProjectClosedError,
	get_open_project,
)

PROJECT_CLOSED = "Project closed"


def run_daily_jobs():
	"""Called by the 09:00 cron. Charging calls Dibsy once per subscription, so it runs on the long queue."""
	frappe.enqueue("afif.recurring.charge_due_subscriptions", queue="long", timeout=3600)
	frappe.enqueue("afif.recurring.send_charge_reminders", queue="long", timeout=3600)


def charge_due_subscriptions(limit=500):
	"""Charge every Active subscription whose next charge date has come. One error doesn't stop the rest."""
	today = getdate()
	names = frappe.get_all(
		"Recurring Donation",
		filters={"status": "Active", "next_charge_date": ("<=", today)},
		pluck="name",
		order_by="next_charge_date asc",
		limit=frappe.utils.cint(limit),
	)

	summary = {"checked": len(names), "charged": [], "skipped": [], "stopped": [], "errors": []}
	for name in names:
		try:
			result = _charge_due(name, today)
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - one bad subscription must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(title=f"Recurring charge failed for {name}", message=frappe.get_traceback())
			summary["errors"].append(name)
			continue
		summary[result].append(name)

	return summary


def _charge_due(name, today):
	subscription = frappe.get_doc("Recurring Donation", name)
	# A charge still waiting for its result (a step-up) or one already made today, even a failed one,
	# means no new charge: at most one attempt a day. charge_recurring checks Pending again under its lock.
	if _has_charge(name, {"payment_status": "Pending"}) or _has_charge(name, {"creation": (">=", today)}):
		return "skipped"

	try:
		get_open_project(subscription.donation_project, subscription.amount)
	except (ProjectClosedError, AmountExceedsRemainingError):
		subscription.stop(PROJECT_CLOSED)
		notify(subscription, "stopped")
		return "stopped"
	except frappe.DoesNotExistError:
		# Unpublished: maybe only for a while, so the subscription is kept for an admin to decide
		frappe.log_error(
			title=f"Recurring charge skipped for {name}: project not published",
			message=subscription.donation_project,
		)
		return "skipped"

	dibsy.charge_recurring(subscription)
	return "charged"


def _has_charge(name, filters):
	return bool(frappe.db.exists("Donation", {"recurring_donation": name, **filters}))


def send_charge_reminders():
	"""
	Remind donors of their next charge, a few days before it (Dibsy Settings). reminder_sent_for holds
	the charge date the reminder was sent for, so each charge gets one reminder, even if the job runs
	twice or a day was missed.
	"""
	today = getdate()
	settings = frappe.get_single("Dibsy Settings")
	longest = max(settings.get_reminder_days("Weekly"), settings.get_reminder_days("Monthly"))
	if not longest:
		return {"sent": [], "errors": []}

	subscriptions = frappe.get_all(
		"Recurring Donation",
		filters={
			"status": "Active",
			"next_charge_date": ("between", [add_days(today, 1), add_days(today, longest)]),
		},
		fields=["name", "frequency", "next_charge_date", "reminder_sent_for"],
	)
	summary = {"sent": [], "errors": []}
	for row in subscriptions:
		charge_date = getdate(row.next_charge_date)
		if row.reminder_sent_for and getdate(row.reminder_sent_for) == charge_date:
			continue
		if (charge_date - today).days > settings.get_reminder_days(row.frequency):
			continue
		try:
			subscription = frappe.get_doc("Recurring Donation", row.name)
			notify(subscription, "reminder", date=charge_date)
			subscription.db_set("reminder_sent_for", charge_date)
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - one bad subscription must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(
				title=f"Recurring reminder failed for {row.name}", message=frappe.get_traceback()
			)
			summary["errors"].append(row.name)
			continue
		summary["sent"].append(row.name)
	return summary


# Draft wording, to be approved by the client before go-live. Kept here rather than in translation
# files because these messages are sent outside any request, in the language stored on the subscription.
MESSAGES = {
	"reminder": {
		"en": {
			"subject": "Your {frequency} donation will be charged on {date}",
			"body": "Dear {name}, this is a reminder that your {frequency} donation of {amount} for "
			"{project} will be charged to your card on {date}.",
			"sms": "{organization}: your {frequency} donation of {amount} for {project} will be charged on "
			"{date}. Manage it: {manage_url}",
		},
		"ar": {
			"subject": "سيُخصم تبرعك {frequency} بتاريخ {date}",
			"body": "عزيزي {name}، نذكّرك بأنه سيُخصم تبرعك {frequency} بمبلغ {amount} لمشروع {project} من "
			"بطاقتك بتاريخ {date}.",
			"sms": "{organization}: سيُخصم تبرعك {frequency} بمبلغ {amount} لمشروع {project} بتاريخ {date}. "
			"للإدارة: {manage_url}",
		},
	},
	"receipt": {
		"en": {
			"subject": "Thank you for your {frequency} donation",
			"body": "Thank you, {name}. We received your {frequency} donation of {amount} for {project}.",
			"sms": "{organization}: thank you, we received your {frequency} donation of {amount} for "
			"{project}. Next charge: {next_date}.",
		},
		"ar": {
			"subject": "شكراً لتبرعك {frequency}",
			"body": "شكراً لك {name}، استلمنا تبرعك {frequency} بمبلغ {amount} لمشروع {project}.",
			"sms": "{organization}: شكراً لك، استلمنا تبرعك {frequency} بمبلغ {amount} لمشروع {project}. "
			"موعد الخصم القادم: {next_date}.",
		},
	},
	"stopped": {
		"en": {
			"subject": "Your recurring donation has been stopped",
			"body": "Dear {name}, the project {project} has reached its target or closed, so your "
			"{frequency} donation has been stopped and your card will not be charged again. "
			"Thank you for your support.",
			"sms": "{organization}: the project {project} has closed, so your {frequency} donation has been "
			"stopped. Your card will not be charged again. Thank you.",
		},
		"ar": {
			"subject": "تم إيقاف تبرعك المتكرر",
			"body": "عزيزي {name}، اكتمل مشروع {project} أو أُغلق، لذلك أوقفنا تبرعك {frequency} ولن يُخصم "
			"أي مبلغ آخر من بطاقتك. شكراً لدعمك.",
			"sms": "{organization}: أُغلق مشروع {project}، لذلك أوقفنا تبرعك {frequency} ولن يُخصم أي مبلغ آخر "
			"من بطاقتك. شكراً لك.",
		},
	},
}

FREQUENCY_LABELS = {
	"en": {"Weekly": "weekly", "Monthly": "monthly", "Annual": "annual"},
	"ar": {"Weekly": "الأسبوعي", "Monthly": "الشهري", "Annual": "السنوي"},
}

DETAIL_LABELS = {
	"en": {
		"project": "Project",
		"amount": "Amount",
		"frequency": "Frequency",
		"date": "Date",
		"reference": "Reference",
		"next_date": "Next charge",
		"card": "Card",
		"manage": "Manage your donation",
	},
	"ar": {
		"project": "المشروع",
		"amount": "المبلغ",
		"frequency": "التكرار",
		"date": "التاريخ",
		"reference": "المرجع",
		"next_date": "موعد الخصم القادم",
		"card": "البطاقة",
		"manage": "إدارة تبرعك",
	},
}


def queue_receipt(donation):
	"""Send the receipt once the charge is committed, so a rolled back save never thanks the donor."""
	frappe.enqueue("afif.recurring.send_receipt", donation=donation.name, enqueue_after_commit=True)


def send_receipt(donation):
	donation = frappe.get_doc("Donation", donation)
	if donation.payment_status != "Paid" or not donation.recurring_donation:
		return
	subscription = frappe.get_doc("Recurring Donation", donation.recurring_donation)
	notify(
		subscription,
		"receipt",
		date=getdate(donation.paid_at),
		reference=donation.reference_id,
		next_date=subscription.next_charge_date,
	)


def notify(subscription, kind, **values):
	"""
	Email the donor (the email is required on a subscription), and send an SMS too when there is a
	mobile number. A channel that fails is logged and never fails the caller: the charge already happened.
	"""
	message = _render(subscription, kind, **values)
	if subscription.donor_email:
		try:
			frappe.sendmail(
				recipients=[subscription.donor_email],
				subject=message["subject"],
				template="recurring_donation_notice",
				args=message["args"],
				reference_doctype=subscription.doctype,
				reference_name=subscription.name,
			)
		except Exception:
			frappe.log_error(
				title=f"Recurring donation {kind} email failed for {subscription.name}",
				message=frappe.get_traceback(),
			)
	if subscription.donor_mobile:
		try:
			from frappe.core.doctype.sms_settings.sms_settings import send_sms

			send_sms(receiver_list=[subscription.donor_mobile], msg=message["sms"], success_msg=False)
		except Exception:
			frappe.log_error(
				title=f"Recurring donation {kind} SMS failed for {subscription.name}",
				message=frappe.get_traceback(),
			)


def _render(subscription, kind, date=None, reference=None, next_date=None):
	lang = subscription.language if subscription.language in ("ar", "en") else "ar"
	settings = frappe.get_single("Dibsy Settings")
	organization = (
		settings.get_organization_ar() if lang == "ar" else settings.get_organization()
	) or settings.get_organization()
	title, title_ar = frappe.db.get_value(
		"Donation Project", subscription.donation_project, ["title", "title_ar"]
	) or (subscription.donation_project, None)
	project = (title_ar if lang == "ar" else None) or title or subscription.donation_project
	labels = DETAIL_LABELS[lang]
	frequency = FREQUENCY_LABELS[lang].get(subscription.frequency, subscription.frequency)
	values = {
		"name": subscription.donor_name or "",
		"organization": organization,
		"project": project,
		"frequency": frequency,
		"amount": f"{frappe.utils.flt(subscription.amount):,.2f} {subscription.currency or ''}".strip(),
		"date": _format_date(date),
		"next_date": _format_date(next_date),
		"manage_url": manage_url(subscription),
	}
	texts = MESSAGES[kind][lang]

	details = [
		(labels["project"], project),
		(labels["amount"], values["amount"]),
		(labels["frequency"], frequency),
	]
	if date:
		details.append((labels["date"], values["date"]))
	if reference:
		details.append((labels["reference"], reference))
	if subscription.card_last4:
		details.append(
			(labels["card"], f"{subscription.card_scheme or ''} •••• {subscription.card_last4}".strip())
		)
	if next_date and kind != "stopped":
		details.append((labels["next_date"], values["next_date"]))

	return {
		"subject": texts["subject"].format(**values),
		"sms": texts["sms"].format(**values),
		"args": {
			"lang": lang,
			"paragraphs": [texts["body"].format(**values)],
			"details": details,
			"manage_url": manage_url(subscription) if kind != "stopped" else None,
			"manage_label": labels["manage"],
			"organization": organization,
		},
	}


def manage_url(subscription):
	"""The donor's self-service page (phase 4), opened with the subscription's secret token."""
	return frappe.utils.get_url(f"/recurring/{subscription.manage_token}")


def _format_date(date):
	return getdate(date).strftime("%d/%m/%Y") if date else ""
