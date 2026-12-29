# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate
from frappe.utils.password import set_encrypted_password

from afif import dibsy, recurring
from afif.afif.doctype.donation_project.donation_project import ProjectClosedError, credit_donation
from afif.afif.doctype.recurring_donation.recurring_donation import due_date, next_due_date_after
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


def deleted():
	response = requests.Response()
	response.status_code = 204
	return response


class RecurringTestCase(DibsyTestCase):
	def setUp(self):
		super().setUp()
		self.enable_dibsy()
		# Queued until the commit, which tests don't make
		void = patch.object(
			recurring, "queue_token_void", side_effect=lambda doc: recurring.void_ended_token(doc.name)
		)
		void.start()
		self.addCleanup(void.stop)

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


class TestDueDates(FrappeTestCase):
	def dates(self, anchor, frequency, cycles):
		return [str(due_date(anchor, frequency, n)) for n in range(cycles)]

	def test_monthly_from_the_31st_uses_the_last_day_of_shorter_months(self):
		self.assertEqual(
			self.dates("2027-01-31", "Monthly", 5),
			["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30", "2027-05-31"],
		)
		self.assertEqual(str(due_date("2028-01-31", "Monthly", 1)), "2028-02-29")

	def test_annual_from_feb_29_uses_feb_28_outside_leap_years(self):
		self.assertEqual(
			self.dates("2028-02-29", "Annual", 5),
			["2028-02-29", "2029-02-28", "2030-02-28", "2031-02-28", "2032-02-29"],
		)

	def test_weekly_keeps_the_weekday_across_month_ends(self):
		dates = self.dates("2027-01-27", "Weekly", 4)
		self.assertEqual(dates, ["2027-01-27", "2027-02-03", "2027-02-10", "2027-02-17"])
		self.assertEqual({getdate(d).weekday() for d in dates}, {getdate("2027-01-27").weekday()})

	def test_no_drift_after_twelve_cycles(self):
		self.assertEqual(str(due_date("2027-01-31", "Monthly", 12)), "2028-01-31")
		self.assertEqual(str(due_date("2027-01-01", "Weekly", 12)), "2027-03-26")
		self.assertEqual(str(due_date("2028-02-29", "Annual", 12)), "2040-02-29")

	def test_next_due_date_is_strictly_after_the_day(self):
		for day, expected in (
			("2027-01-31", "2027-02-28"),  # the first charge
			("2027-02-27", "2027-02-28"),
			("2027-02-28", "2027-03-31"),  # charged on its due date
			("2027-03-05", "2027-03-31"),  # charged late
			("2027-08-15", "2027-08-31"),  # months later: missed cycles are skipped
		):
			with self.subTest(day=day):
				self.assertEqual(str(next_due_date_after("2027-01-31", "Monthly", day)), expected)
		self.assertEqual(str(next_due_date_after("2027-01-01", "Weekly", "2030-06-01")), "2030-06-07")
		self.assertEqual(str(next_due_date_after("2028-02-29", "Annual", "2029-02-28")), "2030-02-28")


class TestActivation(RecurringTestCase):
	def test_first_succeeded_charge_activates_with_card_details(self):
		subscription = self.make_subscription()
		donation = self.first_charge(subscription)

		self.webhook_status(donation, "succeeded")

		subscription = self.subscription(subscription)
		self.assertEqual(subscription.status, "Active")
		self.assertEqual(subscription.start_date, getdate())
		self.assertEqual(subscription.last_charge_date, getdate())
		self.assertEqual(subscription.next_charge_date, due_date(getdate(), "Monthly", 1))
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

	def test_paid_charge_moves_next_charge_date_one_cycle_from_the_due_date(self):
		today = getdate()
		for label, next_before, expected in (
			("on time", today, next_due_date_after(today, "Weekly", today)),
			("late", add_days(today, -3), next_due_date_after(add_days(today, -3), "Weekly", today)),
			# Charge now, before the due date: that cycle is paid, so the next one is after it
			("early", add_days(today, 3), add_days(today, 10)),
		):
			with self.subTest(label):
				subscription = self.make_subscription(
					status="Active", frequency="Weekly", start_date=add_days(next_before, -7)
				)
				subscription.db_set("next_charge_date", next_before)
				donation = self.first_charge(subscription)

				self.webhook_status(donation, "succeeded")

				self.assertEqual(self.subscription(subscription).next_charge_date, getdate(expected))

	def test_one_off_donation_does_not_touch_subscriptions(self):
		donation = self.make_donation()

		dibsy._apply_status(donation.name, dibsy_payment(donation.gateway_transaction_id, "succeeded"))

		self.assertEqual(
			frappe.db.get_value("Donation", donation.name, ["sequence_type", "recurring_donation"]),
			("oneoff", None),
		)


class TestFailedCharges(RecurringTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Dibsy Settings", {"max_failed_attempts": 3, "retry_after_days": "1,3"})
		self.today = getdate()

	def active(self, frequency="Monthly"):
		start = add_days(self.today, -30)
		subscription = self.make_subscription(status="Active", frequency=frequency, start_date=start)
		subscription.db_set("next_charge_date", self.today)
		return subscription

	def fail_charge(self, subscription, code=None, status="failed"):
		donation = self.first_charge(subscription)
		details = {"failureReason": code, "failureMessage": f"{code} message"} if code else {}
		with patch.object(dibsy, "_delete", return_value=deleted()) as delete:
			dibsy._apply_status(
				donation.name, dibsy_payment(donation.gateway_transaction_id, status, details=details)
			)
		self.last_delete = delete
		return self.subscription(subscription)

	def test_temporary_failures_follow_the_retry_days_then_fail(self):
		subscription = self.active()

		subscription = self.fail_charge(subscription, "insufficient_funds")
		self.assertEqual(
			(subscription.failed_attempts, subscription.next_charge_date), (1, add_days(self.today, 1))
		)
		self.assertEqual(subscription.last_failure_reason, "insufficient_funds: insufficient_funds message")

		subscription = self.fail_charge(subscription, "card_declined")
		self.assertEqual(
			(subscription.failed_attempts, subscription.next_charge_date), (2, add_days(self.today, 3))
		)
		self.assertEqual(subscription.status, "Active")

		subscription = self.fail_charge(subscription, "refused_by_issuer")
		self.assertEqual((subscription.status, subscription.failed_attempts), ("Failed", 3))
		self.last_delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")
		self.assertFalse(subscription.get_password("card_token", raise_exception=False))

	def test_a_success_resets_the_count_and_keeps_the_cycle(self):
		subscription = self.active()
		subscription = self.fail_charge(subscription, "insufficient_funds")
		donation = self.first_charge(subscription)

		self.webhook_status(donation, "succeeded")

		subscription = self.subscription(subscription)
		self.assertEqual((subscription.failed_attempts, subscription.status), (0, "Active"))
		self.assertFalse(subscription.last_failure_reason)
		# Anchored on start_date, not on the retry date
		self.assertEqual(
			subscription.next_charge_date,
			next_due_date_after(add_days(self.today, -30), "Monthly", self.today),
		)

	def test_permanent_codes_fail_at_once(self):
		for code in ("card_expired", "invalid_card_number", "possible_fraud", "invalid_cvv"):
			with self.subTest(code=code):
				subscription = self.fail_charge(self.active(), code)

				self.assertEqual(subscription.status, "Failed")
				self.last_delete.assert_called_once()

	def test_expired_step_up_and_missing_codes_count_as_temporary(self):
		for status in ("expired", "cancelled"):
			with self.subTest(status=status):
				subscription = self.fail_charge(self.active(), status=status)

				self.assertEqual((subscription.status, subscription.failed_attempts), ("Active", 1))
				self.assertEqual(subscription.next_charge_date, add_days(self.today, 1))

	def test_server_failure_is_retried_without_counting(self):
		for code in ("ip_not_permitted", "account_error", "api_error"):
			with self.subTest(code=code):
				subscription = self.fail_charge(self.active(), code)

				self.assertEqual((subscription.status, subscription.failed_attempts), ("Active", 0))
				self.assertEqual(subscription.next_charge_date, add_days(self.today, 1))

	def test_a_failed_charge_before_the_due_date_keeps_the_schedule(self):
		due = add_days(self.today, 12)
		for code in ("insufficient_funds", "api_error"):
			with self.subTest(code=code):
				subscription = self.active()
				subscription.db_set({"start_date": add_days(due, -30), "next_charge_date": due})

				subscription = self.fail_charge(subscription, code)

				self.assertEqual((subscription.status, subscription.failed_attempts), ("Active", 0))
				self.assertEqual(subscription.next_charge_date, due)
				self.assertIn(code, subscription.last_failure_reason)

	def test_a_permanent_failure_before_the_due_date_still_ends_it(self):
		subscription = self.active()
		subscription.db_set("next_charge_date", add_days(self.today, 12))

		self.assertEqual(self.fail_charge(subscription, "card_expired").status, "Failed")

	def test_a_late_failure_for_an_older_charge_changes_nothing(self):
		subscription = self.active()
		older = self.first_charge(subscription)
		frappe.db.set_value("Donation", older.name, "payment_status", "Failed", update_modified=False)
		newer = self.first_charge(subscription)
		self.webhook_status(newer, "succeeded")
		frappe.db.set_value("Donation", older.name, "payment_status", "Pending", update_modified=False)
		before = self.subscription(subscription)

		self.webhook_status(older, "failed")

		after = self.subscription(subscription)
		self.assertEqual(
			(after.failed_attempts, after.next_charge_date, after.status),
			(before.failed_attempts, before.next_charge_date, before.status),
		)

	def test_a_repeated_webhook_counts_once(self):
		subscription = self.active()
		donation = self.first_charge(subscription)
		payment = dibsy_payment(
			donation.gateway_transaction_id, "failed", details={"failureReason": "insufficient_funds"}
		)

		dibsy._apply_status(donation.name, payment)
		dibsy._apply_status(donation.name, payment)

		self.assertEqual(self.subscription(subscription).failed_attempts, 1)

	def test_the_last_retry_day_repeats(self):
		frappe.db.set_single_value("Dibsy Settings", {"max_failed_attempts": 5, "retry_after_days": "2"})
		subscription = self.active()
		for attempt in range(1, 4):
			subscription = self.fail_charge(subscription, "insufficient_funds")
			self.assertEqual(subscription.next_charge_date, add_days(self.today, 2), attempt)

	def test_invalid_retry_days_are_refused(self):
		settings = frappe.get_single("Dibsy Settings")
		for value in ("0", "1,a", "1,-2"):
			with self.subTest(value=value):
				settings.retry_after_days = value
				with self.assertRaises(frappe.ValidationError):
					settings.validate()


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


class TestAgreedTerms(RecurringTestCase):
	def test_what_the_donor_agreed_to_cannot_be_changed(self):
		subscription = self.make_subscription(status="Active")
		other_project = frappe.copy_doc(self.project)
		other_project.title = "Another project"
		other_project.insert()

		for field, value in (
			("amount", 5000),
			("frequency", "Weekly"),
			("donation_project", other_project.name),
		):
			with self.subTest(field=field):
				changed = self.subscription(subscription)
				changed.set(field, value)
				with self.assertRaises(frappe.CannotChangeConstantError):
					changed.save()

	def test_contact_details_can_be_corrected(self):
		subscription = self.subscription(self.make_subscription(status="Active"))
		subscription.donor_email = "new@example.com"
		subscription.save()

		self.assertEqual(self.subscription(subscription).donor_email, "new@example.com")


class TestStop(RecurringTestCase):
	def stop(self, subscription, delete_status=204):
		response = requests.Response()
		response.status_code = delete_status
		with patch.object(dibsy, "_delete", return_value=response) as delete:
			self.subscription(subscription).stop("Project closed")
		return delete

	def test_voids_the_token_and_cancels(self):
		subscription = self.make_subscription(status="Active")

		delete = self.stop(subscription)

		delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")
		subscription = self.subscription(subscription)
		self.assertEqual((subscription.status, subscription.cancel_reason), ("Cancelled", "Project closed"))
		self.assertTrue(subscription.cancelled_at)
		self.assertFalse(subscription.get_password("card_token", raise_exception=False))

	def test_cancels_and_keeps_the_token_when_the_void_fails(self):
		subscription = self.make_subscription(status="Active")

		self.stop(subscription, delete_status=500)

		subscription = self.subscription(subscription)
		self.assertEqual(subscription.status, "Cancelled")
		self.assertEqual(subscription.get_password("card_token", raise_exception=False), "tk_test_token")

	def test_a_charge_result_saved_meanwhile_does_not_refuse_the_cancellation(self):
		subscription = self.make_subscription(status="Active")
		opened_by_the_donor = self.subscription(subscription)
		self.subscription(subscription).db_set("last_charge_date", getdate())

		with patch.object(dibsy, "_delete", return_value=deleted()):
			self.assertTrue(opened_by_the_donor.stop("Cancelled by donor"))

		self.assertEqual(opened_by_the_donor.status, "Cancelled")
		self.assertEqual(self.subscription(subscription).last_charge_date, getdate())

	def test_the_token_is_kept_when_the_cancellation_is_not_saved(self):
		subscription = self.make_subscription(status="Active")

		with (
			patch.object(type(subscription), "validate", side_effect=frappe.ValidationError),
			patch.object(dibsy, "_delete") as delete,
			self.assertRaises(frappe.ValidationError),
		):
			self.subscription(subscription).stop("Cancelled by donor")

		delete.assert_not_called()

	def test_stopping_twice_is_harmless(self):
		subscription = self.make_subscription(status="Active")
		self.stop(subscription)

		delete = self.stop(subscription)

		delete.assert_not_called()


class TestCancel(RecurringTestCase):
	def setUp(self):
		super().setUp()
		notify = patch("afif.recurring.notify")
		self.notify = notify.start()
		self.addCleanup(notify.stop)

	def cancel(self, subscription, reason="Donor asked by phone"):
		with patch.object(dibsy, "_delete", return_value=deleted()) as delete:
			result = self.subscription(subscription).cancel_now(reason)
		return result, delete

	def test_voids_the_token_cancels_and_confirms_to_the_donor(self):
		subscription = self.make_subscription(status="Active")

		result, delete = self.cancel(subscription)

		self.assertTrue(result)
		delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")
		subscription = self.subscription(subscription)
		self.assertEqual(
			(subscription.status, subscription.cancel_reason), ("Cancelled", "Donor asked by phone")
		)
		self.assertFalse(subscription.card_token)
		self.assertFalse(subscription.get_password("card_token", raise_exception=False))
		self.assertEqual(self.notify.call_args.args[1], "cancelled")

	def test_cancelling_twice_or_an_ended_subscription_changes_nothing(self):
		subscription = self.make_subscription(status="Active")
		self.cancel(subscription)
		failed = self.make_subscription(status="Failed")

		for ended in (subscription, failed):
			with self.subTest(status=self.subscription(ended).status):
				self.notify.reset_mock()
				result, delete = self.cancel(ended)

				self.assertFalse(result)
				delete.assert_not_called()
				self.notify.assert_not_called()

	def test_a_pending_setup_can_be_cancelled(self):
		subscription = self.make_subscription()

		result, _delete = self.cancel(subscription)

		self.assertTrue(result)
		self.assertEqual(self.subscription(subscription).status, "Cancelled")

	def test_needs_a_reason_and_system_manager(self):
		subscription = self.make_subscription(status="Active")
		with self.assertRaises(frappe.MandatoryError):
			self.cancel(subscription, reason="  ")

		self.addCleanup(frappe.set_user, frappe.session.user)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			self.cancel(subscription)

	def test_the_scheduler_skips_a_cancelled_subscription(self):
		subscription = self.make_subscription(status="Active", start_date=add_days(getdate(), -30))
		subscription.db_set("next_charge_date", getdate())
		self.cancel(subscription)

		with patch.object(dibsy, "_post"), patch.object(frappe.db, "rollback"):
			summary = recurring.charge_due_subscriptions()

		self.assertNotIn(subscription.name, summary["charged"] + summary["skipped"] + summary["errors"])
		self.assertEqual(frappe.get_all("Donation", filters={"recurring_donation": subscription.name}), [])


class TestCreateRecurringDonation(RecurringTestCase):
	def dibsy_post(self, path, payload):
		self.requests.append((path, payload))
		if path == "/customers":
			return {"id": "ct_created", "resource": "customer"}
		return {"id": "pt_first", "status": "open", "_links": {"checkout": {"href": "https://pay.test/3ds"}}}

	def create(self, **overrides):
		from afif.donation_api import create_donation

		values = {
			"donation_project": self.project.name,
			"amount": 50,
			"donor_name": "Test Donor",
			"donor_mobile": "55512345",
			"donor_email": "donor@example.com",
			"frequency": "Monthly",
			"card_token": "tk_new_token",
			"consent": 1,
			"consent_text": "I agree to be charged 50 QAR every month until I cancel.",
			**overrides,
		}
		self.requests = []
		with patch.object(dibsy, "_post", side_effect=self.dibsy_post):
			return create_donation(**values)

	def subscriptions(self):
		return frappe.get_all(
			"Recurring Donation",
			filters={"donation_project": self.project.name},
			fields=["name", "status", "dibsy_customer_id", "consent_at", "consent_text", "frequency"],
		)

	def test_valid_request_creates_subscription_customer_and_first_charge(self):
		result = self.create()

		self.assertEqual(result["payment_url"], "https://pay.test/3ds")
		[subscription] = self.subscriptions()
		self.assertEqual(subscription.status, "Pending Setup")
		self.assertEqual(subscription.frequency, "Monthly")
		self.assertEqual(subscription.dibsy_customer_id, "ct_created")
		self.assertTrue(subscription.consent_at)
		self.assertIn("every month", subscription.consent_text)
		self.assertEqual([path for path, _payload in self.requests], ["/customers", "/payments"])
		payment = self.requests[1][1]
		self.assertEqual(
			(payment["customerId"], payment["cardToken"], payment["sequenceType"]),
			("ct_created", "tk_new_token", "recurring"),
		)

	def test_stores_the_donor_language_for_later_messages(self):
		for lang, expected in (("en", "en"), ("ar", "ar"), (None, "ar"), ("fr", "ar")):
			with self.subTest(lang=lang):
				self.create(lang=lang)
				subscription = frappe.get_last_doc("Recurring Donation")
				self.assertEqual(subscription.language, expected)

	def test_incomplete_requests_are_refused_before_dibsy(self):
		for overrides in (
			{"donor_email": None},
			{"donor_name": "  "},
			{"card_token": None},
			{"consent": 0},
			{"consent_text": ""},
			{"frequency": "Daily"},
		):
			with self.subTest(**overrides):
				with self.assertRaises(frappe.ValidationError):
					self.create(**overrides)

				self.assertEqual(self.requests, [])
				self.assertEqual(self.subscriptions(), [])

	def test_refused_when_recurring_is_switched_off(self):
		frappe.db.set_single_value("Dibsy Settings", "enable_recurring", 0)

		with self.assertRaises(frappe.ValidationError):
			self.create()

		self.assertEqual(self.subscriptions(), [])

	def test_declined_first_charge_is_an_error_and_leaves_setup_pending(self):
		def declined(path, payload):
			if path == "/customers":
				return {"id": "ct_created"}
			return {"id": "pt_first", "status": "failed", "details": {"failureReason": "card_declined"}}

		self.requests = []
		self.dibsy_post = declined

		with self.assertRaises(dibsy.RecurringChargeError):
			self.create()

		[subscription] = self.subscriptions()
		self.assertEqual(subscription.status, "Pending Setup")

	def test_guest_responses_never_expose_card_token_or_customer(self):
		from afif.donation_api import get_recurring_config

		responses = [self.create(), get_recurring_config()]

		dumped = frappe.as_json(responses)
		for secret in ("tk_new_token", "ct_created", "card_token", "dibsy_customer_id"):
			self.assertNotIn(secret, dumped)
		self.assertEqual(responses[1], {"enabled": True, "public_key": "pk_test_123"})

	def test_a_secret_key_in_the_public_key_field_is_never_sent(self):
		from afif.donation_api import get_recurring_config

		set_encrypted_password("Dibsy Settings", "Dibsy Settings", "sk_live_123", "test_api_key")

		self.assertEqual(get_recurring_config(), {"enabled": False})
		with self.assertRaises(frappe.ValidationError):
			frappe.get_single("Dibsy Settings").validate()

	def test_one_off_donation_is_unchanged(self):
		from afif.donation_api import create_donation

		with patch.object(
			dibsy, "create_payment", return_value={"payment_url": "https://pay.test"}
		) as create_payment:
			result = create_donation(self.project.name, 50, is_anonymous=1)

		self.assertEqual(result["payment_url"], "https://pay.test")
		donation = create_payment.call_args.args[0]
		self.assertEqual((donation.sequence_type, donation.donation_frequency), ("oneoff", "One-Time"))
		self.assertFalse(donation.recurring_donation)
		self.assertEqual(self.subscriptions(), [])
