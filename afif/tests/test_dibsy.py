# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import Mock, patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime, random_string
from frappe.utils.password import set_encrypted_password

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
				"image": "/files/test-project.png",
				"location": "inside_qatar",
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

	def enable_dibsy(self):
		for field, value in {
			"is_enabled": 1,
			"enable_recurring": 1,
			"environment": "Test",
			"test_api_base_url": "https://dibsy.test/v2",
			"success_url": "https://afif.test/donation/success",
		}.items():
			frappe.db.set_single_value("Dibsy Settings", field, value)
		set_encrypted_password("Dibsy Settings", "Dibsy Settings", "pk_test_123", "test_api_key")
		set_encrypted_password("Dibsy Settings", "Dibsy Settings", "sk_test_123", "test_secret_key")

	def make_subscription(self, status="Pending Setup", **values):
		subscription = frappe.get_doc(
			{
				"doctype": "Recurring Donation",
				"donation_project": self.project.name,
				"amount": 50,
				"frequency": "Monthly",
				"donor_name": "Test Donor",
				"donor_email": "donor@example.com",
				"donor_mobile": "55512345",
				"card_token": "tk_test_token",
				"dibsy_customer_id": "ct_test_customer",
				**values,
			}
		).insert(ignore_permissions=True)
		if status != "Pending Setup":
			subscription.db_set("status", status)
		return subscription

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
		self.assertEqual(frappe.db.get_value("Donation", donation.name, "failure_code"), "insufficient_funds")

	def test_expired_payment_has_no_failure_code(self):
		donation = self.make_donation()

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "expired"))

		fields = ["payment_status", "failure_reason", "failure_code"]
		self.assertEqual(frappe.db.get_value("Donation", donation.name, fields), ("Failed", "expired", None))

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
		for answer in (
			{"side_effect": http_error(404, {"title": "Not Found"})},
			{"return_value": dibsy_payment("pt_unknown", "succeeded")},
			{"return_value": dibsy_payment("pt_unknown", "succeeded", metadata={"donation": "DON-NONE"})},
		):
			with self.subTest(answer=answer), patch.object(dibsy, "fetch_payment", **answer):
				self.assertEqual(self.call_webhook({"resource": "payment", "id": "pt_unknown"}), "OK")

		with patch.object(dibsy, "fetch_payment") as fetch:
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

	def test_an_unknown_payment_is_retried_while_dibsy_is_unreachable(self):
		"""It may be the payment of a charge that timed out, so the webhook must not be acknowledged."""
		for error in (ConnectionError("Dibsy unreachable"), http_error(401, {}), http_error(500, {})):
			with (
				self.subTest(error=error),
				patch.object(dibsy, "fetch_payment", side_effect=error),
				self.assertRaises(type(error)),
			):
				self.call_webhook({"resource": "payment", "id": "pt_unknown"})

	def test_a_payment_whose_id_was_never_received_is_found_by_its_metadata(self):
		donation = self.make_donation()
		donation.db_set("gateway_transaction_id", None)
		payment = dibsy_payment("pt_late", "succeeded", metadata={"donation": donation.name})

		with patch.object(dibsy, "fetch_payment", return_value=payment):
			self.assertEqual(self.call_webhook({"resource": "payment", "id": "pt_late"}), "OK")
			self.assertEqual(self.call_webhook({"resource": "payment", "id": "pt_late"}), "OK")

		self.assertEqual(
			frappe.db.get_value("Donation", donation.name, ["payment_status", "gateway_transaction_id"]),
			("Paid", "pt_late"),
		)
		self.assertEqual(self.donated_amount(), 100)

	def test_a_donation_with_its_own_payment_is_not_claimed_by_another(self):
		donation = self.make_donation()
		payment = dibsy_payment("pt_other", "succeeded", metadata={"donation": donation.name})

		with patch.object(dibsy, "fetch_payment", return_value=payment):
			self.call_webhook({"resource": "payment", "id": "pt_other"})

		self.assertEqual(
			frappe.db.get_value("Donation", donation.name, ["payment_status", "gateway_transaction_id"]),
			("Pending", donation.gateway_transaction_id),
		)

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


def http_error(status_code, body):
	return requests.HTTPError(response=Mock(status_code=status_code, json=Mock(return_value=body)))


class TestCreateCustomer(DibsyTestCase):
	def test_sends_donor_details_and_stores_customer_id(self):
		subscription = self.make_subscription(dibsy_customer_id=None)

		with patch.object(dibsy, "_post", return_value={"id": "ct_new", "resource": "customer"}) as post:
			dibsy.create_customer(subscription)

		path, payload = post.call_args.args
		self.assertEqual(path, "/customers")
		self.assertEqual(payload["name"], "Test Donor")
		self.assertEqual(payload["email"], "donor@example.com")
		self.assertEqual(payload["phone"], "+97455512345")
		self.assertEqual(payload["metadata"], {"recurringDonation": subscription.name})
		self.assertEqual(
			frappe.db.get_value("Recurring Donation", subscription.name, "dibsy_customer_id"), "ct_new"
		)


class TestChargeRecurring(DibsyTestCase):
	def setUp(self):
		super().setUp()
		self.enable_dibsy()

	def charge(self, subscription, response):
		mock = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
		with patch.object(dibsy, "_post", **mock) as post:
			self.last_post = post
			return dibsy.charge_recurring(subscription), post

	def charges(self, subscription):
		return frappe.get_all(
			"Donation",
			filters={"recurring_donation": subscription.name},
			fields=["name", "payment_status", "sequence_type", "gateway_transaction_id", "failure_reason"],
		)

	def test_sends_the_documented_on_demand_fields(self):
		subscription = self.make_subscription()

		result, post = self.charge(
			subscription,
			{"id": "pt_first", "status": "open", "_links": {"checkout": {"href": "https://pay.test/3ds"}}},
		)

		path, payload = post.call_args.args
		self.assertEqual(path, "/payments")
		self.assertEqual(payload["method"], "creditcard")
		self.assertEqual(payload["sequenceType"], "recurring")
		self.assertEqual(payload["customerId"], "ct_test_customer")
		self.assertEqual(payload["cardToken"], "tk_test_token")
		self.assertEqual(payload["amount"], {"value": "50.00", "currency": "QAR"})
		self.assertTrue(payload["description"])
		self.assertTrue(payload["redirectUrl"].startswith("https://afif.test/donation/success?ref="))
		self.assertTrue(payload["webhookUrl"].endswith("/api/method/afif.dibsy.dibsy_webhook"))
		self.assertEqual(payload["metadata"]["recurringDonation"], subscription.name)
		self.assertEqual(payload["metadata"]["donation"], result["donation"])

	def test_open_charge_returns_checkout_and_stays_pending(self):
		subscription = self.make_subscription()

		result, _post = self.charge(
			subscription,
			{"id": "pt_first", "status": "open", "_links": {"checkout": {"href": "https://pay.test/3ds"}}},
		)

		self.assertEqual(result["checkout_url"], "https://pay.test/3ds")
		[charge] = self.charges(subscription)
		self.assertEqual(
			(charge.payment_status, charge.sequence_type, charge.gateway_transaction_id),
			("Pending", "recurring", "pt_first"),
		)

	def test_succeeded_charge_is_paid_at_once(self):
		subscription = self.make_subscription(status="Active")

		result, _post = self.charge(
			subscription, {"id": "pt_later", "status": "succeeded", "method": "creditcard"}
		)

		self.assertEqual(result["checkout_url"], "")
		self.assertEqual(self.charges(subscription)[0].payment_status, "Paid")
		self.assertEqual(self.donated_amount(), 50)

	def test_failed_charge_stores_the_reason(self):
		subscription = self.make_subscription(status="Active")

		self.charge(
			subscription,
			{
				"id": "pt_later",
				"status": "failed",
				"details": {"failureReason": "insufficient_funds", "failureMessage": "No balance."},
			},
		)

		[charge] = self.charges(subscription)
		self.assertEqual(charge.payment_status, "Failed")
		self.assertEqual(charge.failure_reason, "insufficient_funds: No balance.")

	def test_refused_request_fails_the_charge(self):
		subscription = self.make_subscription(status="Active")

		with self.assertRaises(dibsy.RecurringChargeError):
			self.charge(
				subscription,
				http_error(
					422,
					{
						"status": 422,
						"title": "Unprocessable Entity",
						"details": "Invalid card token",
						"fieldName": "cardToken",
					},
				),
			)

		[charge] = self.charges(subscription)
		self.assertEqual(charge.payment_status, "Failed")
		self.assertIn("Invalid card token", charge.failure_reason)
		self.assertEqual(frappe.db.get_value("Donation", charge.name, "failure_code"), "api_error")

	def test_unknown_outcome_keeps_the_charge_pending(self):
		for error in (requests.Timeout("read timed out"), http_error(408, {}), http_error(502, {})):
			with self.subTest(error=error):
				subscription = self.make_subscription(status="Active")

				with self.assertRaises(frappe.ValidationError):
					self.charge(subscription, error)

				self.assertEqual(self.charges(subscription)[0].payment_status, "Pending")

	def test_no_second_charge_while_one_is_pending(self):
		subscription = self.make_subscription(status="Active")
		self.charge(
			subscription,
			{"id": "pt_one", "status": "open", "_links": {"checkout": {"href": "https://pay.test/3ds"}}},
		)

		with self.assertRaises(frappe.ValidationError):
			self.charge(subscription, {"id": "pt_two", "status": "succeeded"})

		self.last_post.assert_not_called()
		self.assertEqual(len(self.charges(subscription)), 1)

	def test_a_cancellation_just_before_the_request_stops_the_charge(self):
		subscription = self.make_subscription(status="Active")

		# The first commit releases the lock that a cancellation is waiting for
		def cancelled_by_the_donor():
			frappe.db.set_value("Recurring Donation", subscription.name, "status", "Cancelled")

		with (
			patch.object(frappe.db, "commit", side_effect=cancelled_by_the_donor),
			patch.object(dibsy, "_post") as post,
			self.assertRaises(dibsy.ChargeNotAllowedError),
		):
			dibsy.charge_recurring(subscription)

		post.assert_not_called()
		self.assertEqual([charge.payment_status for charge in self.charges(subscription)], ["Failed"])

	def test_setup_with_a_failed_first_charge_is_never_charged(self):
		subscription = self.make_subscription()
		self.charge(subscription, {"id": "pt_first", "status": "failed"})

		with self.assertRaises(frappe.ValidationError):
			self.charge(subscription, {"id": "pt_again", "status": "succeeded"})

		self.last_post.assert_not_called()

	def test_cancelled_and_failed_subscriptions_are_not_charged(self):
		for status in ("Cancelled", "Failed"):
			with self.subTest(status=status):
				subscription = self.make_subscription(status=status)

				with self.assertRaises(frappe.ValidationError):
					self.charge(subscription, {"id": "pt_x", "status": "succeeded"})

				self.last_post.assert_not_called()


class TestCheckoutPayment(DibsyTestCase):
	def test_one_off_checkout_payload_is_unchanged(self):
		self.enable_dibsy()
		donation = self.make_donation()

		with patch.object(
			dibsy,
			"_post",
			return_value={"id": "pt_one", "_links": {"checkout": {"href": "https://pay.test"}}},
		) as post:
			result = dibsy.create_payment(donation)

		payload = post.call_args.args[1]
		self.assertEqual(result["payment_url"], "https://pay.test")
		for recurring_field in ("method", "sequenceType", "customerId", "cardToken"):
			self.assertNotIn(recurring_field, payload)
		self.assertNotIn("recurringDonation", payload["metadata"])


def http_response(status_code):
	response = requests.Response()
	response.status_code = status_code
	return response


class TestVoidCardToken(DibsyTestCase):
	def void(self, subscription, status_code):
		with patch.object(dibsy, "_delete", return_value=http_response(status_code)) as delete:
			try:
				return dibsy.void_card_token(subscription), delete
			except requests.HTTPError:
				return "error", delete

	def test_deletes_the_customer_card_token(self):
		subscription = self.make_subscription(status="Active")

		voided, delete = self.void(subscription, 204)

		self.assertTrue(voided)
		delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")

	def test_already_deleted_token_counts_as_voided(self):
		voided, _delete = self.void(self.make_subscription(status="Active"), 404)

		self.assertTrue(voided)

	def test_other_errors_are_raised(self):
		for status_code in (401, 500):
			with self.subTest(status_code=status_code):
				voided, _delete = self.void(self.make_subscription(status="Active"), status_code)
				self.assertEqual(voided, "error")

	def test_nothing_to_void_without_a_token(self):
		subscription = self.make_subscription(status="Active", card_token=None)

		voided, delete = self.void(subscription, 204)

		self.assertFalse(voided)
		delete.assert_not_called()

	def test_a_token_without_a_customer_is_only_removed_here(self):
		subscription = self.make_subscription(dibsy_customer_id=None)

		voided, delete = self.void(subscription, 204)

		self.assertTrue(voided)
		delete.assert_not_called()


class TestCardTokensInLogs(DibsyTestCase):
	"""A card token can charge the donor's card, so the Error Log must not hold any."""

	def setUp(self):
		super().setUp()
		self.enable_dibsy()
		log = patch.object(frappe, "log_error")
		self.log_error = log.start()
		self.addCleanup(log.stop)

	def assert_logged_without_token(self):
		self.log_error.assert_called()
		self.assertNotIn("tk_", str(self.log_error.call_args_list))

	def test_a_failed_void(self):
		subscription = self.make_subscription(status="Active")
		response = http_response(500)
		response.url = "https://dibsy.test/v2/customers/ct_test_customer/card-tokens/tk_test_token"

		with patch.object(dibsy, "_delete", return_value=response):
			self.assertFalse(subscription.void_card_token())

		self.assert_logged_without_token()

	def test_a_card_that_is_not_listed(self):
		subscription = self.make_subscription(status="Active")

		with patch.object(dibsy, "list_card_tokens", return_value=[{"id": "tk_other"}]):
			subscription.update_card_details()

		self.assert_logged_without_token()

	def test_an_answer_that_echoes_the_token(self):
		donation = self.make_donation()
		payment = dibsy_payment(donation.gateway_transaction_id, "something new", cardToken="tk_test_token")

		dibsy._apply_status(donation.name, payment)

		self.assert_logged_without_token()

	def test_a_failed_charge(self):
		subscription = self.make_subscription(status="Active")

		with (
			patch.object(requests, "post", return_value=http_response(500)) as post,
			self.assertRaises(frappe.ValidationError),
		):
			dibsy.charge_recurring(subscription)

		self.assertEqual(post.call_args.kwargs["json"]["cardToken"], "tk_test_token")
		self.assertTrue(post.call_args.kwargs["timeout"])
		self.assert_logged_without_token()


class TestLinkPayment(DibsyTestCase):
	def link(self, donation, payment_id, answer):
		mock = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
		frappe.local.response = frappe._dict()
		with patch.object(dibsy, "fetch_payment", **mock):
			dibsy.link_payment(donation.name, payment_id)
		return frappe.local.response

	def unanswered(self):
		donation = self.make_donation()
		donation.db_set("gateway_transaction_id", None)
		return donation

	def test_links_and_applies_the_payment_of_the_donation(self):
		donation = self.unanswered()
		payment = dibsy_payment("pt_found", "succeeded", metadata={"donation": donation.name})

		response = self.link(donation, " pt_found ", payment)

		self.assertEqual((response.http_status_code, response.data), (200, {"payment_status": "Paid"}))
		self.assertEqual(self.status_of(donation), "Paid")
		self.assertEqual(self.donated_amount(), 100)

	def test_refuses_anything_dibsy_does_not_confirm(self):
		donation = self.unanswered()
		other = self.unanswered()
		for payment_id, answer in (
			("pt_x", dibsy_payment("pt_x", "succeeded", metadata={"donation": other.name})),
			("pt_x", dibsy_payment("pt_x", "succeeded")),
			("pt_x", http_error(404, {})),
			("x/../pt_x", dibsy_payment("pt_x", "succeeded", metadata={"donation": donation.name})),
		):
			with self.subTest(payment_id=payment_id, answer=answer):
				with self.assertRaises(frappe.ValidationError):
					self.link(donation, payment_id, answer)

				self.assertEqual((self.status_of(donation), self.status_of(other)), ("Pending", "Pending"))

	def test_needs_system_manager(self):
		donation = self.unanswered()
		self.addCleanup(frappe.set_user, frappe.session.user)
		frappe.set_user("Guest")

		with self.assertRaises(frappe.PermissionError):
			self.link(donation, "pt_x", dibsy_payment("pt_x", "succeeded"))
