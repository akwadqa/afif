# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

"""
Scheduling for recurring donations. Dibsy has no subscriptions: it charges a saved card token
only when we ask, so this module decides when each subscription is charged.
"""

import frappe
from frappe.utils import getdate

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
