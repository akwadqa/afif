# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

"""
Scheduling for recurring donations. Dibsy has no subscriptions: it charges a saved card token
only when we ask, so this module decides when each subscription is charged.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, getdate, now_datetime

from afif import dibsy
from afif.afif.doctype.donation_project.donation_project import (
	AmountExceedsRemainingError,
	ProjectClosedError,
	get_open_project,
)
from afif.afif.doctype.recurring_donation.recurring_donation import ENDED_STATUSES, SERVER_FAILURES

PROJECT_CLOSED = "Project closed"
AMOUNT_ABOVE_REMAINING = "Amount above what the project still needs"


def run_daily_jobs():
	"""Called by the 09:00 cron. Charging calls Dibsy once per subscription, so it runs on the long queue."""
	frappe.enqueue("afif.recurring.charge_due_subscriptions", queue="long", timeout=3600)
	frappe.enqueue("afif.recurring.send_charge_reminders", queue="long", timeout=3600)
	frappe.enqueue("afif.recurring.send_expiry_warnings", queue="long", timeout=3600)
	frappe.enqueue("afif.recurring.retry_token_voids", queue="long", timeout=3600)
	frappe.enqueue("afif.recurring.alert_unconfirmed_charges", queue="long")
	frappe.enqueue("afif.recurring.cancel_abandoned_setups", queue="long", timeout=3600)


def charge_due_subscriptions(limit=500):
	"""
	Charge every Active subscription whose next charge date has come. One error doesn't stop the rest,
	except when our Dibsy account is at fault: every charge would be refused, so the rest wait for the
	next run.

	`limit` counts charge attempts only. Skipped subscriptions keep their old date and come first, so
	counting them could leave no room for the ones that can be charged.
	"""
	today = getdate()
	names = frappe.get_all(
		"Recurring Donation",
		filters={"status": "Active", "next_charge_date": ("<=", today)},
		pluck="name",
		order_by="next_charge_date asc",
	)

	summary = {"due": len(names), "charged": [], "skipped": [], "stopped": [], "errors": []}
	for name in names:
		if len(summary["charged"]) + len(summary["errors"]) >= frappe.utils.cint(limit):
			break
		try:
			result = _charge_due(name, today)
			frappe.db.commit()
		except dibsy.DibsyAccountError as exc:
			frappe.db.rollback()
			summary["errors"].append(name)
			_report_paused_charges(exc)
			break
		except Exception:  # noqa: BLE001 - one bad subscription must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(title=f"Recurring charge failed for {name}", message=frappe.get_traceback())
			summary["errors"].append(name)
			continue
		summary[result].append(name)

	return summary


def _report_paused_charges(exc):
	frappe.log_error(title="Recurring charges paused", message=frappe.get_traceback())
	# A refused charge already alerts admin through its own failure notice
	if isinstance(exc, dibsy.DibsyAccountRefusedError):
		return
	alert_admins(
		"Recurring donations are not being charged",
		f"<p>{exc}</p><p>Please correct Dibsy Settings. No donor is charged or affected until then, and "
		"the waiting charges are made on the next daily run.</p>",
	)


def _charge_due(name, today):
	subscription = frappe.get_doc("Recurring Donation", name)
	# A charge still waiting for its result (a step-up) or one already made today, even a failed one,
	# means no new charge: at most one attempt a day. Checked again below, once it is locked.
	if _has_charge(name, {"payment_status": "Pending"}) or _has_charge(name, {"creation": (">=", today)}):
		return "skipped"

	try:
		get_open_project(subscription.donation_project, subscription.amount)
	except (ProjectClosedError, AmountExceedsRemainingError) as exc:
		_stop_for_project(subscription, exc)
		return "stopped"
	except frappe.DoesNotExistError:
		# Unpublished: maybe only for a while, so the subscription is kept. This cycle is left out, or the
		# donor would be charged without notice on the day the project is published again.
		subscription.skip_cycle()
		frappe.log_error(
			title=f"Recurring charge skipped for {name}: project not published",
			message=subscription.donation_project,
		)
		return "skipped"

	try:
		charge = dibsy.charge_recurring(
			subscription, still_due=lambda s: getdate(s.next_charge_date) <= today
		)
	except dibsy.ChargeNotAllowedError:
		# Charged or cancelled by someone else since the checks above
		return "skipped"
	after_charge(subscription, charge)
	return "charged"


def _stop_for_project(subscription, exc):
	"""Stop a subscription its project can't take any more, and tell the donor which of the two reasons it is."""
	if isinstance(exc, AmountExceedsRemainingError):
		subscription.stop(AMOUNT_ABOVE_REMAINING)
		notify(subscription, "stopped_amount")
	else:
		subscription.stop(PROJECT_CLOSED)
		notify(subscription, "stopped")


def after_charge(subscription, charge):
	"""A later charge that needs 3-D Secure again (step-up): the donor isn't there, so send them the link."""
	if charge.get("status") == "open" and charge.get("checkout_url"):
		notify(subscription, "step_up", checkout_url=charge["checkout_url"])


def _has_charge(name, filters):
	return bool(frappe.db.exists("Donation", {"recurring_donation": name, **filters}))


# Donor-started payments from the manage page, on top of the scheduler's own attempt
DONOR_ATTEMPTS_PER_DAY = 3


class PayRefused(frappe.ValidationError):
	"""Nothing can be charged from the manage page right now; the message says why."""


def can_pay(subscription):
	"""A retry is waiting (e.g. after an expired step-up) and no charge is waiting for its result."""
	return (
		subscription.status == "Active"
		and frappe.utils.cint(subscription.failed_attempts) > 0
		and not _has_charge(subscription.name, {"payment_status": "Pending"})
	)


def manage_view(subscription, lang):
	"""What the donor's manage page shows. Never the token, the customer, contact details or consent IP."""
	title, title_ar = frappe.db.get_value(
		"Donation Project", subscription.donation_project, ["title", "title_ar"]
	) or (subscription.donation_project, None)
	active = subscription.status == "Active"
	card = (
		f"{subscription.card_scheme or ''} •••• {subscription.card_last4}".strip()
		if subscription.card_last4
		else None
	)
	return {
		"status": subscription.status,
		"project": (title_ar if lang == "ar" else None) or title,
		"amount": frappe.utils.flt(subscription.amount),
		"currency": subscription.currency,
		"frequency": subscription.frequency,
		"start_date": _iso(subscription.start_date),
		"last_charge_date": _iso(subscription.last_charge_date),
		"next_charge_date": _iso(subscription.next_charge_date) if active else None,
		"card": card,
		"retrying": active and frappe.utils.cint(subscription.failed_attempts) > 0,
		"can_pay": can_pay(subscription),
		"can_cancel": subscription.status in ("Pending Setup", "Active"),
		"cancelled_at": _iso(subscription.cancelled_at),
	}


def pay_now(subscription):
	"""
	Charge a retry while the donor is on the manage page, so a step-up can be completed at once.
	The donor is there, so the scheduler's one attempt a day doesn't apply, but a few a day do.
	Returns the URL to send the donor to: the 3-D Secure checkout, or the success page.
	"""
	if not can_pay(subscription):
		if _has_charge(subscription.name, {"payment_status": "Pending"}):
			raise PayRefused(_("A payment is already in progress. Please try again in 15 minutes."))
		raise PayRefused(_("There is nothing to pay right now."))

	key = pay_attempts_key(subscription)
	attempts = frappe.utils.cint(frappe.cache.get_value(key))
	if attempts >= DONOR_ATTEMPTS_PER_DAY:
		raise PayRefused(_("Too many payment attempts today. Please try again tomorrow."))
	frappe.cache.set_value(key, attempts + 1, expires_in_sec=24 * 60 * 60)

	try:
		get_open_project(subscription.donation_project, subscription.amount)
	except (ProjectClosedError, AmountExceedsRemainingError) as exc:
		_stop_for_project(subscription, exc)
		if isinstance(exc, AmountExceedsRemainingError):
			raise PayRefused(
				_("This project now needs less than your donation amount, so your donation has stopped.")
			) from None
		raise PayRefused(
			_("This project is no longer accepting donations, so your donation has stopped.")
		) from None
	except frappe.DoesNotExistError:
		raise PayRefused(_("This project isn't accepting donations right now.")) from None

	try:
		charge = dibsy.charge_recurring(
			subscription, still_due=lambda s: frappe.utils.cint(s.failed_attempts) > 0
		)
	except dibsy.ChargeNotAllowedError as exc:
		raise PayRefused(str(exc)) from None
	if charge["status"] == "failed":
		raise dibsy.RecurringChargeError(
			_("The card could not be charged. Please try again with another card.")
		)
	return charge["checkout_url"] or charge["redirect_url"]


def pay_attempts_key(subscription):
	return f"afif:recurring_pay:{subscription.name}:{getdate()}"


def _iso(value):
	return str(getdate(value)) if value else None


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
			# While retrying, the failed-charge message already gave the date of the next try
			"failed_attempts": 0,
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
			if not frappe.db.get_value("Donation Project", subscription.donation_project, "published"):
				# Left out already, so that publishing the project before that date doesn't charge without
				# a reminder
				subscription.skip_cycle()
				frappe.db.commit()
				continue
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
	# A charge that was already in progress when the donation ended
	"final_receipt": {
		"en": {
			"subject": "Thank you for your donation",
			"body": "Thank you, {name}. We received your donation of {amount} for {project}. This payment was "
			"already in progress when your {frequency} donation ended. Your card will not be charged again.",
			"sms": "{organization}: thank you, we received your donation of {amount} for {project}. Your "
			"{frequency} donation has ended, and your card will not be charged again.",
		},
		"ar": {
			"subject": "شكراً لتبرعك",
			"body": "شكراً لك {name}، استلمنا تبرعك بمبلغ {amount} لمشروع {project}. كانت هذه الدفعة قيد "
			"التنفيذ عندما توقف تبرعك {frequency}، ولن يُخصم أي مبلغ آخر من بطاقتك.",
			"sms": "{organization}: شكراً لك، استلمنا تبرعك بمبلغ {amount} لمشروع {project}. توقف تبرعك "
			"{frequency}، ولن يُخصم أي مبلغ آخر من بطاقتك.",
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

MESSAGES.update(
	{
		"charge_failed": {
			"en": {
				"subject": "We couldn't charge your {frequency} donation",
				"body": "Dear {name}, we couldn't charge your {frequency} donation of {amount} for "
				"{project}. {reason} We will try again on {next_date}.",
				"sms": "{organization}: we couldn't charge your {frequency} donation of {amount} for "
				"{project}. {reason} We will try again on {next_date}.",
			},
			"ar": {
				"subject": "تعذّر خصم تبرعك {frequency}",
				"body": "عزيزي {name}، تعذّر خصم تبرعك {frequency} بمبلغ {amount} لمشروع {project}. {reason} "
				"سنحاول مرة أخرى بتاريخ {next_date}.",
				"sms": "{organization}: تعذّر خصم تبرعك {frequency} بمبلغ {amount} لمشروع {project}. {reason} "
				"سنحاول مرة أخرى بتاريخ {next_date}.",
			},
		},
		"failed": {
			"en": {
				"subject": "Your {frequency} donation has stopped",
				"body": "Dear {name}, we couldn't charge your card for your {frequency} donation of {amount} "
				"for {project}, so the donation has stopped and your card will not be charged again. "
				"{reason} You are welcome to subscribe again with a new card.",
				"sms": "{organization}: we couldn't charge your card, so your {frequency} donation for "
				"{project} has stopped. {reason} You can subscribe again with a new card: {donate_url}",
			},
			"ar": {
				"subject": "توقف تبرعك {frequency}",
				"body": "عزيزي {name}، تعذّر خصم تبرعك {frequency} بمبلغ {amount} لمشروع {project} من بطاقتك، "
				"لذلك توقف التبرع ولن يُخصم أي مبلغ آخر. {reason} يسعدنا أن تشترك من جديد ببطاقة أخرى.",
				"sms": "{organization}: تعذّر الخصم من بطاقتك، لذلك توقف تبرعك {frequency} لمشروع {project}. "
				"{reason} يمكنك الاشتراك من جديد ببطاقة أخرى: {donate_url}",
			},
		},
		"step_up": {
			"en": {
				"subject": "Please confirm your {frequency} donation",
				"body": "Dear {name}, your bank asks you to confirm your {frequency} donation of {amount} "
				"for {project} with 3-D Secure. The link is valid for 15 minutes. If it has expired, you "
				"can complete the payment later from your donation page.",
				"sms": "{organization}: your bank asks you to confirm your {frequency} donation of {amount}. "
				"The link is valid for 15 minutes: {checkout_url} If it has expired: {manage_url}",
			},
			"ar": {
				"subject": "يرجى تأكيد تبرعك {frequency}",
				"body": "عزيزي {name}، يطلب البنك تأكيد تبرعك {frequency} بمبلغ {amount} لمشروع {project} "
				"عبر 3-D Secure. الرابط صالح لمدة 15 دقيقة، وإن انتهت صلاحيته يمكنك إتمام الدفع لاحقاً من "
				"صفحة تبرعك.",
				"sms": "{organization}: يطلب البنك تأكيد تبرعك {frequency} بمبلغ {amount}. "
				"الرابط صالح لمدة 15 دقيقة: {checkout_url} وإن انتهت صلاحيته: {manage_url}",
			},
		},
	}
)

MESSAGES["card_expiring"] = {
	"en": {
		"subject": "The card for your {frequency} donation is expiring",
		"body": "Dear {name}, the card you use for your {frequency} donation of {amount} for {project} "
		"has an expiry date of {date}, before the next charge on {next_date}, so that charge will fail "
		"and the donation will stop. To keep donating, please subscribe again with a new card. The first "
		"payment is taken on the day you subscribe.",
		"sms": "{organization}: your card's expiry date is {date}, before the next charge of your "
		"{frequency} donation for {project} on {next_date}. To keep donating, subscribe again with a new "
		"card: {donate_url}",
	},
	"ar": {
		"subject": "بطاقة تبرعك {frequency} على وشك الانتهاء",
		"body": "عزيزي {name}، تنتهي صلاحية البطاقة التي تستخدمها لتبرعك {frequency} بمبلغ {amount} لمشروع "
		"{project} بتاريخ {date}، أي قبل الخصم القادم بتاريخ {next_date}، لذلك سيتعذّر الخصم وسيتوقف "
		"التبرع. لمواصلة التبرع، يرجى الاشتراك من جديد ببطاقة أخرى، وتُخصم الدفعة الأولى يوم الاشتراك.",
		"sms": "{organization}: تنتهي صلاحية بطاقتك بتاريخ {date} قبل الخصم القادم بتاريخ {next_date} "
		"لتبرعك {frequency} لمشروع {project}. لمواصلة التبرع اشترك من جديد ببطاقة أخرى: {donate_url}",
	},
}

# The project is still open, so the donor is invited to give what it still needs
MESSAGES["stopped_amount"] = {
	"en": {
		"subject": "Your {frequency} donation has been stopped",
		"body": "Dear {name}, the project {project} now needs less than your donation amount of {amount}, so "
		"your {frequency} donation has been stopped and your card will not be charged again. You are "
		"welcome to donate a smaller amount or choose another project. Thank you for your support.",
		"sms": "{organization}: the project {project} now needs less than your donation amount, so your "
		"{frequency} donation has been stopped. Your card will not be charged again. To donate a smaller "
		"amount or choose another project: {donate_url}",
	},
	"ar": {
		"subject": "تم إيقاف تبرعك {frequency}",
		"body": "عزيزي {name}، المبلغ المتبقي لمشروع {project} أصبح أقل من مبلغ تبرعك {amount}، لذلك أوقفنا "
		"تبرعك {frequency} ولن يُخصم أي مبلغ آخر من بطاقتك. يسعدنا أن تتبرع بمبلغ أقل أو تختار مشروعاً آخر. "
		"شكراً لدعمك.",
		"sms": "{organization}: المبلغ المتبقي لمشروع {project} أصبح أقل من مبلغ تبرعك، لذلك أوقفنا تبرعك "
		"{frequency} ولن يُخصم أي مبلغ آخر من بطاقتك. للتبرع بمبلغ أقل أو اختيار مشروع آخر: {donate_url}",
	},
}

MESSAGES["cancelled"] = {
	"en": {
		"subject": "Your {frequency} donation has been cancelled",
		"body": "Dear {name}, your {frequency} donation of {amount} for {project} has been cancelled, "
		"and your card will not be charged again. Thank you for your support.",
		"sms": "{organization}: your {frequency} donation for {project} has been cancelled. Your card will "
		"not be charged again. Thank you.",
	},
	"ar": {
		"subject": "تم إلغاء تبرعك {frequency}",
		"body": "عزيزي {name}، تم إلغاء تبرعك {frequency} بمبلغ {amount} لمشروع {project}، ولن يُخصم أي "
		"مبلغ آخر من بطاقتك. شكراً لدعمك.",
		"sms": "{organization}: تم إلغاء تبرعك {frequency} لمشروع {project}، ولن يُخصم أي مبلغ آخر من "
		"بطاقتك. شكراً لك.",
	},
}

# The button of an email, and the labels of its dates, for messages that have them
ACTIONS = {
	"failed": {"url": "donate_url", "en": "Donate again", "ar": "تبرّع من جديد"},
	"stopped_amount": {"url": "donate_url", "en": "Donate again", "ar": "تبرّع من جديد"},
	"step_up": {"url": "checkout_url", "en": "Confirm the payment", "ar": "تأكيد الدفع"},
	"charge_failed": {"next_label": "retry_date"},
	"card_expiring": {
		"url": "donate_url",
		"en": "Subscribe with a new card",
		"ar": "الاشتراك ببطاقة جديدة",
		"date_label": "card_expires",
	},
}
# Dibsy's failureMessage is English only, so donors get these instead, by failure code. Codes that
# are about us, or that could alarm the donor, get the general sentence.
FAILURE_TEXTS = {
	"en": {
		"insufficient_funds": "There wasn't enough balance on the card.",
		"card_declined": "The card's withdrawal limit was reached.",
		"refused_by_issuer": "The bank refused the payment.",
		"authentication_failed": "The 3-D Secure check wasn't completed.",
		"card_expired": "The card has expired.",
		"invalid_card_number": "The card details are no longer valid.",
		"invalid_cvv": "The card details are no longer valid.",
		"possible_fraud": "The bank refused the payment.",
		"expired": "The payment wasn't confirmed in time.",
		"": "The payment could not be completed.",
	},
	"ar": {
		"insufficient_funds": "لم يكن رصيد البطاقة كافياً.",
		"card_declined": "تم بلوغ حد السحب في البطاقة.",
		"refused_by_issuer": "رفض البنك عملية الدفع.",
		"authentication_failed": "لم يكتمل التحقق عبر 3-D Secure.",
		"card_expired": "انتهت صلاحية البطاقة.",
		"invalid_card_number": "بيانات البطاقة لم تعد صالحة.",
		"invalid_cvv": "بيانات البطاقة لم تعد صالحة.",
		"possible_fraud": "رفض البنك عملية الدفع.",
		"expired": "لم يتم تأكيد عملية الدفع في الوقت المحدد.",
		"": "تعذّر إتمام عملية الدفع.",
	},
}


def failure_text(code, lang):
	texts = FAILURE_TEXTS[lang]
	return texts.get(code or "", texts[""]) if code is not None else ""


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
		"retry_date": "Next try",
		"card_expires": "Card expires",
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
		"retry_date": "المحاولة القادمة",
		"card_expires": "تنتهي البطاقة",
		"card": "البطاقة",
		"manage": "إدارة تبرعك",
	},
}


# A donor who subscribes again is charged at once, so the warning only comes close to the next charge
EXPIRY_WARNING_DAYS = 30


def send_expiry_warnings():
	"""
	Warn donors whose card expires before their next charge, which would then fail and stop the
	donation. expiry_warned_for holds the expiry date warned about, so each card is warned about once.
	"""
	subscriptions = frappe.get_all(
		"Recurring Donation",
		filters={
			"status": "Active",
			"next_charge_date": ("<=", add_days(getdate(), EXPIRY_WARNING_DAYS)),
		},
		pluck="name",
	)
	summary = {"sent": [], "errors": []}
	for name in subscriptions:
		try:
			subscription = frappe.get_doc("Recurring Donation", name)
			expires_on = subscription.card_expires_on()
			if not expires_on or expires_on >= getdate(subscription.next_charge_date):
				continue
			if subscription.expiry_warned_for and getdate(subscription.expiry_warned_for) == expires_on:
				continue
			notify(subscription, "card_expiring", date=expires_on, next_date=subscription.next_charge_date)
			subscription.db_set("expiry_warned_for", expires_on)
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - one bad subscription must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(title=f"Card expiry warning failed for {name}", message=frappe.get_traceback())
			summary["errors"].append(name)
			continue
		summary["sent"].append(name)
	return summary


def queue_token_void(subscription):
	"""Void the card token once the end of the subscription is committed."""
	frappe.enqueue(
		"afif.recurring.void_ended_token", subscription=subscription.name, enqueue_after_commit=True
	)


def void_ended_token(subscription):
	subscription = frappe.get_doc("Recurring Donation", subscription)
	if subscription.status in ENDED_STATUSES:
		subscription.void_card_token()


def retry_token_voids():
	"""
	Void again the card tokens of ended subscriptions that Dibsy couldn't void at the time. A token is
	only kept after a failed void, so every stored token of an ended subscription is one to retry.
	"""
	auth = frappe.qb.Table("__Auth")
	subscription = frappe.qb.DocType("Recurring Donation")
	names = (
		frappe.qb.from_(auth)
		.join(subscription)
		.on(auth.name == subscription.name)
		.select(subscription.name)
		.where(
			(auth.doctype == "Recurring Donation")
			& (auth.fieldname == "card_token")
			& subscription.status.isin(ENDED_STATUSES)
		)
	).run(pluck=True)

	summary = {"voided": [], "errors": []}
	for name in names:
		# Logs its own error and keeps the token when Dibsy fails again
		voided = frappe.get_doc("Recurring Donation", name).void_card_token()
		frappe.db.commit()
		summary["voided" if voided else "errors"].append(name)
	return summary


def cancel_abandoned_setups(min_age_hours=24):
	"""
	Cancel the sign-ups whose first payment never succeeded. They can't be charged again, but would keep
	the donor's card token. The donor isn't messaged: they never had a recurring donation.
	"""
	names = frappe.get_all(
		"Recurring Donation",
		filters={
			"status": "Pending Setup",
			"creation": ("<", add_to_date(now_datetime(), hours=-frappe.utils.cint(min_age_hours))),
		},
		pluck="name",
	)
	summary = {"cancelled": [], "errors": []}
	for name in names:
		# Its first payment may still turn out paid
		if _has_charge(name, {"payment_status": "Pending"}):
			continue
		try:
			frappe.get_doc("Recurring Donation", name).stop("Sign-up not completed")
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - one bad subscription must not stop the rest of the batch
			frappe.db.rollback()
			frappe.log_error(title=f"Sign-up clean-up failed for {name}", message=frappe.get_traceback())
			summary["errors"].append(name)
			continue
		summary["cancelled"].append(name)
	return summary


def alert_unconfirmed_charges(min_age_minutes=60):
	"""
	Email admins the charges whose request got no answer from Dibsy and no webhook since. The donor may
	have paid, and the subscription isn't charged again until each one is settled, so the alert repeats
	every day.
	"""
	charges = frappe.get_all(
		"Donation",
		filters={
			"recurring_donation": ("is", "set"),
			"payment_status": "Pending",
			"gateway_transaction_id": ("is", "not set"),
			"creation": ("<", add_to_date(now_datetime(), minutes=-frappe.utils.cint(min_age_minutes))),
		},
		fields=["name", "recurring_donation", "amount", "currency", "reference_id", "creation"],
		order_by="creation asc",
	)
	if not charges:
		return []

	rows = "".join(
		f"<li>{charge.name} ({charge.recurring_donation}): {frappe.utils.flt(charge.amount):,.2f} "
		f"{charge.currency or ''}, {charge.creation:%d/%m/%Y %H:%M}, reference {charge.reference_id}</li>"
		for charge in charges
	)
	alert_admins(
		f"{len(charges)} recurring charge(s) without an answer from Dibsy",
		"<p>Dibsy didn't answer these charge requests, so the donor may have paid. Their subscriptions "
		f"won't be charged again until each one is settled:</p><ul>{rows}</ul>"
		"<p>Search for the reference in Dibsy. If the payment exists, open the Donation and use "
		"<b>Link Dibsy payment</b>. Only if Dibsy has no payment for it, delete the Donation: the "
		"subscription is then charged again on the next run.</p>",
	)
	return [charge.name for charge in charges]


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
		"final_receipt" if subscription.status in ENDED_STATUSES else "receipt",
		date=getdate(donation.paid_at),
		reference=donation.reference_id,
		next_date=subscription.next_charge_date,
	)


def queue_failure_notice(donation, decision):
	"""Tell the donor (and admin when needed) once the failed charge and its outcome are committed."""
	frappe.enqueue(
		"afif.recurring.send_failure_notice",
		donation=donation.name,
		decision=decision,
		enqueue_after_commit=True,
	)


def send_failure_notice(donation, decision):
	donation = frappe.get_doc("Donation", donation)
	subscription = frappe.get_doc("Recurring Donation", donation.recurring_donation)
	# An expired step-up has no failure code, only its status in the reason
	code = donation.failure_code or ("expired" if donation.failure_reason == "expired" else "")
	if decision == "failed":
		notify(subscription, "failed", failure_code=code)
		alert_admins(
			f"Recurring donation {subscription.name} has failed",
			f"Its card can no longer be charged ({donation.failure_reason}). The card token was voided "
			f"and the donor was told to subscribe again. Last charge: {donation.name}.",
		)
	elif code not in SERVER_FAILURES:
		# Our own errors are nothing the donor can act on, and may repeat every day until we fix them
		notify(subscription, "charge_failed", failure_code=code, next_date=subscription.next_charge_date)
	if donation.failure_code in SERVER_FAILURES:
		alert_admins(
			f"Dibsy refused a recurring charge for {subscription.name}",
			f"Donation {donation.name} failed with {donation.failure_reason}. This points at our server "
			"or request (e.g. the API key, or the server IP not allowed by Dibsy), not at the donor's card. "
			f"It will be tried again on {subscription.next_charge_date}, without counting against the donor. "
			"If the cause is our account, the other charges of that daily run wait for the next one too.",
		)


def alert_admins(subject, message):
	"""Email the users of the alert role in Dibsy Settings. Never fails the caller."""
	try:
		from frappe.utils.user import get_users_with_role

		role = frappe.get_single("Dibsy Settings").get_alert_role()
		recipients = [user for user in get_users_with_role(role) if frappe.utils.validate_email_address(user)]
		if not recipients:
			frappe.log_error(title=f"No recipients for the alert: {subject}", message=message)
			return
		frappe.sendmail(recipients=recipients, subject=subject, message=message)
	except Exception:
		frappe.log_error(title=f"Alert failed: {subject}", message=frappe.get_traceback())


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


# "example.com", "https:", "<a>": a name is typed by a guest and the email may be someone else's, and
# mail apps turn even a plain address into a link
LINK_IN_NAME = re.compile(r"[<>/@:]|\w\.\w")
NEUTRAL_NAMES = {"en": "donor", "ar": "المتبرع الكريم"}


def _name_in_message(name, lang):
	name = (name or "").strip()
	return NEUTRAL_NAMES[lang] if LINK_IN_NAME.search(name) else name


# Messages after which the subscription has ended, so they carry no manage link
ENDED = ("stopped", "stopped_amount", "failed", "cancelled", "final_receipt")


def _render(
	subscription, kind, date=None, reference=None, next_date=None, failure_code=None, checkout_url=None
):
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
		"name": _name_in_message(subscription.donor_name, lang),
		"organization": organization,
		"project": project,
		"frequency": frequency,
		"amount": f"{frappe.utils.flt(subscription.amount):,.2f} {subscription.currency or ''}".strip(),
		"date": _format_date(date),
		"next_date": _format_date(next_date),
		"manage_url": manage_url(subscription),
		"reason": failure_text(failure_code, lang),
		"checkout_url": checkout_url or "",
		"donate_url": frappe.utils.get_url("/donate"),
	}
	texts = MESSAGES[kind][lang]

	details = [
		(labels["project"], project),
		(labels["amount"], values["amount"]),
		(labels["frequency"], frequency),
	]
	if date:
		details.append((labels[ACTIONS.get(kind, {}).get("date_label", "date")], values["date"]))
	if reference:
		details.append((labels["reference"], reference))
	if subscription.card_last4:
		details.append(
			(labels["card"], f"{subscription.card_scheme or ''} •••• {subscription.card_last4}".strip())
		)
	if next_date and kind not in ENDED:
		details.append((labels[ACTIONS.get(kind, {}).get("next_label", "next_date")], values["next_date"]))
	action = ACTIONS.get(kind) if "url" in ACTIONS.get(kind, {}) else None

	return {
		"subject": texts["subject"].format(**values),
		"sms": texts["sms"].format(**values),
		"args": {
			"lang": lang,
			"paragraphs": [texts["body"].format(**values)],
			"details": details,
			"manage_url": manage_url(subscription) if kind not in ENDED else None,
			"manage_label": labels["manage"],
			"action_url": values[action["url"]] if action else None,
			"action_label": action[lang] if action else None,
			"organization": organization,
		},
	}


def manage_url(subscription):
	"""The donor's self-service page (phase 4), opened with the subscription's secret token."""
	return frappe.utils.get_url(f"/recurring/{subscription.manage_token}")


def _format_date(date):
	return getdate(date).strftime("%d/%m/%Y") if date else ""
