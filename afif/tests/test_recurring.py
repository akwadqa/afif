# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import patch

import frappe
import requests
from frappe.utils import add_days, getdate

from afif import dibsy, recurring
from afif.afif.doctype.donation_project.donation_project import credit_donation
from afif.afif.doctype.recurring_donation.test_recurring_donation import RecurringTestCase


def deleted():
	response = requests.Response()
	response.status_code = 204
	return response


class SchedulerTestCase(RecurringTestCase):
	# Test data is only rolled back at the end of each class, so subscriptions from earlier tests are
	# still there: assertions look at the test's own subscriptions, never at whole lists.

	def due_subscription(self, next_charge_date=None, frequency="Monthly", status="Active", **values):
		"""A subscription whose next charge falls on `next_charge_date` (today by default)."""
		next_charge_date = getdate(next_charge_date or getdate())
		cycle = {"Weekly": -7, "Monthly": -30, "Annual": -365}[frequency]
		return self.make_subscription(
			status=status,
			frequency=frequency,
			start_date=add_days(next_charge_date, cycle),
			next_charge_date=next_charge_date,
			**values,
		)

	def charges(self, subscription):
		return frappe.get_all(
			"Donation", filters={"recurring_donation": subscription.name}, pluck="payment_status"
		)


class TestChargeDueSubscriptions(SchedulerTestCase):
	def run_job(self, status="succeeded", post=None):
		def dibsy_post(path, payload):
			return {"id": f"pt_{frappe.generate_hash(length=10)}", "status": status, "method": "creditcard"}

		with (
			patch.object(dibsy, "_post", side_effect=post or dibsy_post) as self.post,
			patch.object(dibsy, "_delete", return_value=deleted()) as self.delete,
			# The job rolls back a failed subscription; keep the test's own data
			patch.object(frappe.db, "rollback"),
		):
			return recurring.charge_due_subscriptions()

	def test_charges_due_active_subscriptions_and_moves_the_date(self):
		due = self.due_subscription()
		overdue = self.due_subscription(add_days(getdate(), -2))

		summary = self.run_job()

		self.assertTrue({due.name, overdue.name} <= set(summary["charged"]))
		for subscription in (due, overdue):
			self.assertEqual(self.charges(subscription), ["Paid"])
			self.assertGreater(self.subscription(subscription).next_charge_date, getdate())
		payment = self.post.call_args.args[1]
		self.assertEqual((payment["sequenceType"], payment["method"]), ("recurring", "creditcard"))

	def test_leaves_subscriptions_that_are_not_due_or_not_active(self):
		later = self.due_subscription(add_days(getdate(), 1))
		pending_setup = self.due_subscription(status="Pending Setup")
		cancelled = self.due_subscription(status="Cancelled")
		failed = self.due_subscription(status="Failed")

		summary = self.run_job()

		for subscription in (later, pending_setup, cancelled, failed):
			self.assertNotIn(subscription.name, summary["charged"])
			self.assertEqual(self.charges(subscription), [])

	def test_running_twice_on_one_day_charges_once(self):
		for status in ("succeeded", "failed", "open"):
			with self.subTest(status=status):
				subscription = self.due_subscription()

				self.run_job(status)
				# A failed charge keeps the date (phase 3 adds the retry dates), so make it due again
				subscription.db_set("next_charge_date", getdate())
				second = self.run_job(status)

				self.assertEqual(len(self.charges(subscription)), 1)
				self.assertIn(subscription.name, second["skipped"])

	def test_closed_project_stops_the_subscription_and_voids_the_token(self):
		subscription = self.due_subscription()
		credit_donation(self.project.name, 10000)

		summary = self.run_job()

		self.assertIn(subscription.name, summary["stopped"])
		self.assertEqual(self.charges(subscription), [])
		self.delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")
		subscription = self.subscription(subscription)
		self.assertEqual((subscription.status, subscription.cancel_reason), ("Cancelled", "Project closed"))

	def test_amount_above_what_is_left_stops_the_subscription(self):
		subscription = self.due_subscription()
		credit_donation(self.project.name, 9980)

		summary = self.run_job()

		self.assertIn(subscription.name, summary["stopped"])
		self.assertEqual(self.subscription(subscription).status, "Cancelled")

	def test_unpublished_project_is_skipped_and_kept(self):
		subscription = self.due_subscription()
		frappe.db.set_value("Donation Project", self.project.name, "published", 0)

		summary = self.run_job()

		self.assertIn(subscription.name, summary["skipped"])
		self.assertEqual(self.charges(subscription), [])
		self.assertEqual(self.subscription(subscription).status, "Active")

	def test_one_error_does_not_stop_the_others(self):
		broken = self.due_subscription(add_days(getdate(), -1))
		working = self.due_subscription()

		def dibsy_post(path, payload):
			if payload["metadata"]["recurringDonation"] == broken.name:
				raise ConnectionError("Dibsy unreachable")
			return {"id": f"pt_{frappe.generate_hash(length=10)}", "status": "succeeded"}

		summary = self.run_job(post=dibsy_post)

		self.assertIn(broken.name, summary["errors"])
		self.assertIn(working.name, summary["charged"])
		self.assertEqual(self.charges(working), ["Paid"])
