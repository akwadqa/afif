# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from afif import dibsy
from afif.afif.doctype.donation_project.donation_project import ProjectClosedError, credit_donation
from afif.tests.test_dibsy import DibsyTestCase, dibsy_payment

CARD_TOKEN = {
	"resource": "card_token",
	"id": "tk_test_token",
	"cardBin": "424242",
	"cardLast4": "4242",
	"cardHolder": "Test Donor",
	"cardScheme": "VISA",
	"expiry": "12/29",
	"expiresAt": "2029-12-31T23:59:59Z",
}


class RecurringTestCase(DibsyTestCase):
	def setUp(self):
		super().setUp()
		self.enable_dibsy()

	def first_charge(self, subscription):
		with patch.object(
			dibsy,
			"_post",
			return_value={
				"id": f"pt_{frappe.generate_hash(length=10)}",
				"status": "open",
				"_links": {"checkout": {"href": "https://pay.test/3ds"}},
			},
		):
			result = dibsy.charge_recurring(subscription)
		return frappe.get_doc("Donation", result["donation"])

	def webhook_status(self, donation, status, card_tokens=(CARD_TOKEN,)):
		"""Apply a status the way the webhook does: re-fetched from Dibsy, then written onto the Donation."""
		with patch.object(dibsy, "list_card_tokens", return_value=list(card_tokens)) as list_tokens:
			dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, status))
		return list_tokens

	def subscription(self, subscription):
		return frappe.get_doc("Recurring Donation", subscription.name)


class TestActivation(RecurringTestCase):
	def test_first_succeeded_charge_activates_with_card_details(self):
		subscription = self.make_subscription()
		donation = self.first_charge(subscription)

		self.webhook_status(donation, "succeeded")

		subscription = self.subscription(subscription)
		self.assertEqual(subscription.status, "Active")
		self.assertEqual(subscription.start_date, getdate())
		self.assertEqual(subscription.last_charge_date, getdate())
		self.assertEqual(
			(subscription.card_scheme, subscription.card_last4, subscription.card_expiry),
			("VISA", "4242", "12/29"),
		)
		self.assertEqual(subscription.token_expires_at, getdate("2029-12-31"))
		self.assertEqual(self.donated_amount(), 50)

	def test_failed_or_expired_first_charge_never_activates(self):
		for status in ("failed", "expired", "cancelled"):
			with self.subTest(status=status):
				subscription = self.make_subscription()
				donation = self.first_charge(subscription)

				self.webhook_status(donation, status)

				self.assertEqual(self.subscription(subscription).status, "Pending Setup")
				with self.assertRaises(frappe.ValidationError):
					self.first_charge(subscription)

	def test_card_details_error_does_not_block_activation(self):
		subscription = self.make_subscription()
		donation = self.first_charge(subscription)

		with patch.object(dibsy, "list_card_tokens", side_effect=ConnectionError("Dibsy unreachable")):
			dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "succeeded"))

		subscription = self.subscription(subscription)
		self.assertEqual(subscription.status, "Active")
		self.assertFalse(subscription.card_last4)

	def test_later_paid_charge_moves_last_charge_date_only(self):
		subscription = self.make_subscription(status="Active", start_date="2026-11-01")
		subscription.db_set({"failed_attempts": 1, "last_failure_reason": "insufficient_funds"})
		donation = self.first_charge(subscription)

		list_tokens = self.webhook_status(donation, "succeeded")

		subscription = self.subscription(subscription)
		self.assertEqual(subscription.start_date, getdate("2026-11-01"))
		self.assertEqual(subscription.last_charge_date, getdate())
		self.assertEqual(subscription.failed_attempts, 0)
		self.assertFalse(subscription.last_failure_reason)
		list_tokens.assert_not_called()

	def test_one_off_donation_does_not_touch_subscriptions(self):
		donation = self.make_donation()

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "succeeded"))

		self.assertEqual(
			frappe.db.get_value("Donation", donation.name, ["sequence_type", "recurring_donation"]),
			("oneoff", None),
		)


class TestChargeNow(RecurringTestCase):
	def charge_now(self, subscription, response=None):
		response = response or {"id": "pt_now", "status": "succeeded", "method": "creditcard"}
		with patch.object(dibsy, "_post", return_value=response) as post:
			self.last_post = post
			return self.subscription(subscription).charge_now()

	def test_charges_an_active_subscription(self):
		subscription = self.make_subscription(status="Active")

		result = self.charge_now(subscription)

		self.assertEqual(result["status"], "succeeded")
		self.assertEqual(frappe.db.get_value("Donation", result["donation"], "payment_status"), "Paid")

	def test_refuses_a_subscription_that_is_not_active(self):
		subscription = self.make_subscription()

		with self.assertRaises(frappe.ValidationError):
			self.charge_now(subscription)

		self.last_post.assert_not_called()

	def test_refuses_a_closed_project(self):
		subscription = self.make_subscription(status="Active")
		credit_donation(self.project.name, 10000)

		with self.assertRaises(ProjectClosedError):
			self.charge_now(subscription)

		self.last_post.assert_not_called()

	def test_needs_system_manager(self):
		subscription = self.make_subscription(status="Active")
		self.addCleanup(frappe.set_user, frappe.session.user)
		frappe.set_user("Guest")

		with self.assertRaises(frappe.PermissionError):
			self.charge_now(subscription)
