# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime, random_string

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

	def test_a_payment_of_another_donation_changes_nothing(self):
		donation = self.make_donation()
		other = self.make_donation()
		own_id = donation.gateway_transaction_id

		for payment in (
			dibsy_payment(other.gateway_transaction_id, "succeeded"),
			dibsy_payment(own_id, "succeeded", metadata={"donation": other.name}),
		):
			with self.subTest(payment=payment):
				dibsy._apply_status(donation.name, payment)

				self.assertEqual(self.status_of(donation), "Pending")
				self.assertEqual(self.donated_amount(), 0)

		dibsy._apply_status(
			donation.name, dibsy_payment(own_id, "succeeded", metadata={"donation": donation.name})
		)
		self.assertEqual(self.status_of(donation), "Paid")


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

	def test_an_id_that_is_not_a_plain_payment_id_is_ignored(self):
		"""A list acts as a filter operator and "/../" changes the fetched payment: both must stop here."""
		victim = self.make_donation(amount=5000)
		paid = dibsy_payment("pt_mine", "succeeded")

		with patch.object(dibsy, "fetch_payment", return_value=paid) as fetch:
			for payment_id in (
				["in", [victim.gateway_transaction_id, "/../pt_mine?"]],
				["!=", "/../pt_mine?"],
				{"like": "pt_%"},
				"x/../pt_mine",
				"pt_mine?",
				"pt_mine\n",
				12345,
				"",
				None,
			):
				with self.subTest(payment_id=payment_id):
					self.assertEqual(self.call_webhook({"resource": "payment", "id": payment_id}), "OK")

		self.assertEqual(self.status_of(victim), "Pending")
		self.assertEqual(self.donated_amount(), 0)
		fetch.assert_not_called()

	def test_a_body_that_is_not_an_object_is_acknowledged(self):
		self.assertEqual(self.call_webhook(["not", "an", "object"]), "OK")

	def test_webhook_applies_fetched_status(self):
		donation = self.make_donation()

		with patch.object(
			dibsy, "fetch_payment", return_value=dibsy_payment(donation.gateway_transaction_id, "succeeded")
		):
			self.assertEqual(
				self.call_webhook({"resource": "payment", "id": donation.gateway_transaction_id}), "OK"
			)

		self.assertEqual(self.status_of(donation), "Paid")


class TestReconcilePendingDonations(DibsyTestCase):
	def reconcile(self, statuses, **kwargs):
		"""Run the job with Dibsy answering from `statuses` (payment id -> status); others stay open."""

		def fetch(payment_id):
			status = statuses.get(payment_id, "open")
			if isinstance(status, Exception):
				raise status
			return dibsy_payment(payment_id, status)

		kwargs.setdefault("min_age_minutes", 0)
		with patch.object(dibsy, "fetch_payment", side_effect=fetch):
			return dibsy.reconcile_pending_donations(**kwargs)

	def set_created(self, donation, **delta):
		frappe.db.set_value(
			"Donation", donation.name, "creation", add_to_date(now_datetime(), **delta), update_modified=False
		)

	def test_stuck_donations_get_their_dibsy_status(self):
		paid = self.make_donation()
		expired = self.make_donation()

		self.reconcile({paid.gateway_transaction_id: "succeeded", expired.gateway_transaction_id: "expired"})

		self.assertEqual(self.status_of(paid), "Paid")
		self.assertEqual(self.status_of(expired), "Failed")
		self.assertEqual(self.donated_amount(), 100)

	def test_recent_old_final_and_untracked_donations_are_skipped(self):
		recent = self.make_donation()
		old = self.make_donation()
		self.set_created(old, days=-10)
		failed = self.make_donation(payment_status="Failed")
		untracked = self.make_donation()
		untracked.db_set("gateway_transaction_id", None)
		succeeded = {d.gateway_transaction_id: "succeeded" for d in (recent, old, failed)}

		self.reconcile(succeeded, min_age_minutes=30)

		self.assertEqual(self.status_of(recent), "Pending")
		self.assertEqual(self.status_of(old), "Pending")
		self.assertEqual(self.status_of(failed), "Failed")
		self.assertEqual(self.status_of(untracked), "Pending")

	def test_dry_run_reports_without_changing_anything(self):
		donation = self.make_donation()

		summary = self.reconcile({donation.gateway_transaction_id: "settled"}, dry_run=1)

		self.assertEqual(self.status_of(donation), "Pending")
		row = next(r for r in summary["rows"] if r["donation"] == donation.name)
		self.assertEqual((row["dibsy_status"], row["would_become"]), ("settled", "Paid"))

	def test_one_fetch_error_does_not_stop_the_others(self):
		broken = self.make_donation()
		paid = self.make_donation()

		# The job rolls back a failed donation; keep the test's own data
		with patch.object(frappe.db, "rollback"):
			summary = self.reconcile(
				{
					broken.gateway_transaction_id: ConnectionError("Dibsy unreachable"),
					paid.gateway_transaction_id: "succeeded",
				}
			)

		self.assertIn(broken.name, summary["errors"])
		self.assertEqual(self.status_of(paid), "Paid")
