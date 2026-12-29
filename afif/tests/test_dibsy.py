# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import random_string

from afif import dibsy


def dibsy_payment(payment_id, status, **extra):
	return {"id": payment_id, "resource": "payment", "status": status, "method": "creditcard", **extra}


class DibsyTestCase(FrappeTestCase):
	def setUp(self):
		# dibsy commits after each status change; keep test data inside the test transaction
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)

		program = frappe.get_doc(
			{"doctype": "Donation Program", "title": f"Program {random_string(6)}", "published": 1}
		).insert()
		self.project = frappe.get_doc(
			{
				"doctype": "Donation Project",
				"program": program.name,
				"title": f"Project {random_string(6)}",
				"published": 1,
				"required_amount": 10000,
			}
		).insert()

	def make_donation(self, payment_status="Pending", amount=100):
		donation = frappe.get_doc(
			{
				"doctype": "Donation",
				"donation_project": self.project.name,
				"amount": amount,
				"is_anonymous": 1,
				"gateway_transaction_id": f"pt_{random_string(18)}",
			}
		).insert(ignore_permissions=True)
		if payment_status != "Pending":
			donation.db_set("payment_status", payment_status)
		return donation

	def donated_amount(self):
		return frappe.db.get_value("Donation Project", self.project.name, "donated_amount") or 0

	def status_of(self, donation):
		return frappe.db.get_value("Donation", donation.name, "payment_status")


class TestApplyStatus(DibsyTestCase):
	def test_settled_marks_pending_donation_paid_and_credits_once(self):
		donation = self.make_donation()

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "settled"))
		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "settled"))

		self.assertEqual(self.status_of(donation), "Paid")
		self.assertEqual(self.donated_amount(), 100)

	def test_refund_and_unknown_statuses_leave_donation_unchanged(self):
		for status in ("refunded", "partially refunded", "something new"):
			with self.subTest(status=status):
				donation = self.make_donation(payment_status="Failed")

				dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, status))

				self.assertEqual(self.status_of(donation), "Failed")

	def test_paid_donation_is_never_downgraded(self):
		donation = self.make_donation(payment_status="Paid")

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "failed"))

		self.assertEqual(self.status_of(donation), "Paid")

	def test_on_hold_keeps_donation_pending(self):
		donation = self.make_donation()

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "on hold"))

		self.assertEqual(self.status_of(donation), "Pending")

	def test_failed_payment_stores_dibsy_failure_reason(self):
		donation = self.make_donation()
		payment = dibsy_payment(
			donation.gateway_transaction_id,
			"failed",
			details={
				"failureReason": "insufficient_funds",
				"failureMessage": "There is an insufficient balance in your bank account.",
			},
		)

		dibsy._apply_status(donation.name, payment)

		self.assertEqual(self.status_of(donation), "Failed")
		self.assertEqual(
			frappe.db.get_value("Donation", donation.name, "failure_reason"),
			"insufficient_funds: There is an insufficient balance in your bank account.",
		)


class TestWebhook(DibsyTestCase):
	def call_webhook(self, payload):
		with patch("frappe.request", new=Mock(get_json=Mock(return_value=payload))):
			return dibsy.dibsy_webhook()

	def test_fetch_error_is_raised_so_dibsy_retries(self):
		donation = self.make_donation()

		with (
			patch.object(dibsy, "fetch_payment", side_effect=ConnectionError("Dibsy unreachable")),
			self.assertRaises(ConnectionError),
		):
			self.call_webhook({"resource": "payment", "id": donation.gateway_transaction_id})

		self.assertEqual(self.status_of(donation), "Pending")

	def test_unknown_payment_and_empty_body_are_acknowledged(self):
		with patch.object(dibsy, "fetch_payment") as fetch:
			self.assertEqual(self.call_webhook({"resource": "payment", "id": "pt_unknown"}), "OK")
			self.assertEqual(self.call_webhook({}), "OK")
			self.assertEqual(self.call_webhook({"resource": "payment-link", "id": "pl_x"}), "OK")

		fetch.assert_not_called()

	def test_webhook_applies_fetched_status(self):
		donation = self.make_donation()

		with patch.object(
			dibsy, "fetch_payment", return_value=dibsy_payment(donation.gateway_transaction_id, "succeeded")
		):
			self.assertEqual(
				self.call_webhook({"resource": "payment", "id": donation.gateway_transaction_id}), "OK"
			)

		self.assertEqual(self.status_of(donation), "Paid")
