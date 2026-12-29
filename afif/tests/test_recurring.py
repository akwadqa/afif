# Copyright (c) 2026, Akwad and Contributors
# See license.txt

from unittest.mock import Mock, patch

import frappe
import jinja2
import requests
from frappe.utils import add_days, add_to_date, getdate, now_datetime

from afif import dibsy, recurring
from afif.afif.doctype.donation_project.donation_project import credit_donation
from afif.afif.doctype.recurring_donation.recurring_donation import next_due_date_after
from afif.afif.doctype.recurring_donation.test_recurring_donation import RecurringTestCase
from afif.tests.test_dibsy import dibsy_payment


def deleted():
	response = requests.Response()
	response.status_code = 204
	return response


class SchedulerTestCase(RecurringTestCase):
	# Test data is only rolled back at the end of each class, so subscriptions from earlier tests are
	# still there: assertions look at the test's own subscriptions, never at whole lists.

	def setUp(self):
		super().setUp()
		self.sendmail = self.start_patch(patch.object(frappe, "sendmail"))
		self.send_sms = self.start_patch(patch("frappe.core.doctype.sms_settings.sms_settings.send_sms"))

	def start_patch(self, patcher):
		mock = patcher.start()
		self.addCleanup(patcher.stop)
		return mock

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
	def run_job(self, status="succeeded", post=None, **kwargs):
		def dibsy_post(path, payload):
			return {"id": f"pt_{frappe.generate_hash(length=10)}", "status": status, "method": "creditcard"}

		with (
			patch.object(dibsy, "_post", side_effect=post or dibsy_post) as self.post,
			patch.object(dibsy, "_delete", return_value=deleted()) as self.delete,
			# The job rolls back a failed subscription; keep the test's own data
			patch.object(frappe.db, "rollback"),
		):
			return recurring.charge_due_subscriptions(**kwargs)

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

	def test_a_charge_paid_while_the_job_was_deciding_is_not_repeated(self):
		subscription = self.due_subscription()

		def charged_by_an_admin_meanwhile(*_args):
			if not self.charges(subscription):
				dibsy.charge_recurring(subscription)

		with patch.object(recurring, "get_open_project", side_effect=charged_by_an_admin_meanwhile):
			summary = self.run_job()

		self.assertEqual(self.charges(subscription), ["Paid"])
		self.assertIn(subscription.name, summary["skipped"])

	def test_closed_project_stops_the_subscription_and_voids_the_token(self):
		subscription = self.due_subscription(language="en")
		credit_donation(self.project.name, 10000)

		summary = self.run_job()

		self.assertIn(subscription.name, summary["stopped"])
		self.assertEqual(self.charges(subscription), [])
		self.delete.assert_called_once_with("/customers/ct_test_customer/card-tokens/tk_test_token")
		subscription = self.subscription(subscription)
		self.assertEqual((subscription.status, subscription.cancel_reason), ("Cancelled", "Project closed"))
		self.assertIn("stopped", self.sendmail.call_args.kwargs["subject"])
		self.assertEqual(self.send_sms.call_args.kwargs["receiver_list"], ["+97455512345"])

	def test_amount_above_what_is_left_stops_the_subscription_with_its_own_message(self):
		credit_donation(self.project.name, 9980)
		for lang, reason in (("en", "now needs less than your donation amount"), ("ar", "أقل من مبلغ تبرعك")):
			with self.subTest(lang=lang):
				subscription = self.due_subscription(language=lang)

				summary = self.run_job()

				self.assertIn(subscription.name, summary["stopped"])
				after = self.subscription(subscription)
				self.assertEqual(
					(after.status, after.cancel_reason),
					("Cancelled", "Amount above what the project still needs"),
				)
				email = self.sendmail.call_args.kwargs["args"]
				self.assertIn(reason, email["paragraphs"][0])
				self.assertTrue(email["action_url"].endswith("/donate"))
				self.assertIsNone(email["manage_url"])
				self.assertIn(reason, self.send_sms.call_args.kwargs["msg"])

	def test_unpublished_project_leaves_the_cycle_out_and_keeps_the_subscription(self):
		subscription = self.due_subscription(add_days(getdate(), -2), failed_attempts=1)
		frappe.db.set_value("Donation Project", self.project.name, "published", 0)

		summary = self.run_job()

		self.assertIn(subscription.name, summary["skipped"])
		self.assertEqual(self.charges(subscription), [])
		after = self.subscription(subscription)
		self.assertEqual((after.status, after.failed_attempts), ("Active", 0))
		self.assertEqual(after.next_charge_date, next_due_date_after(after.start_date, "Monthly", getdate()))

		frappe.db.set_value("Donation Project", self.project.name, "published", 1)
		self.run_job()
		self.assertEqual(self.charges(subscription), [])

	def test_skipped_subscriptions_leave_room_for_the_others(self):
		waiting = self.due_subscription(add_days(getdate(), -500))
		self.first_charge(waiting)
		chargeable = self.due_subscription(add_days(getdate(), -499))
		over_the_limit = self.due_subscription(add_days(getdate(), -498))

		summary = self.run_job(limit=1)

		self.assertIn(waiting.name, summary["skipped"])
		self.assertEqual(summary["charged"], [chargeable.name])
		self.assertEqual(self.charges(over_the_limit), [])

	def test_our_own_account_error_pauses_the_run_and_costs_no_donor_anything(self):
		from afif.tests.test_dibsy import http_error

		blocked = {"id": "pt_ip", "status": "failed", "details": {"failureReason": "ip_not_permitted"}}
		for answer in (
			{"side_effect": http_error(401, {"title": "Unauthorized"})},
			{"side_effect": http_error(429, {"title": "Too many requests"})},
			{"return_value": blocked},
		):
			with self.subTest(answer=answer):
				first = self.due_subscription(add_days(getdate(), -400), failed_attempts=2)
				second = self.due_subscription(add_days(getdate(), -399))

				with patch.object(dibsy, "_post", **answer) as post, patch.object(frappe.db, "rollback"):
					recurring.charge_due_subscriptions()

				post.assert_called_once()
				self.assertEqual((self.charges(first), self.charges(second)), (["Failed"], []))
				first, second = self.subscription(first), self.subscription(second)
				self.assertEqual(
					(first.status, first.failed_attempts, first.next_charge_date),
					("Active", 2, add_days(getdate(), 1)),
				)
				self.assertEqual(second.next_charge_date, add_days(getdate(), -399))
				for subscription in (first, second):
					subscription.db_set("status", "Cancelled")

	def test_a_mistake_in_the_settings_alerts_admin_once_and_creates_no_donation(self):
		first, second = self.due_subscription(), self.due_subscription()
		frappe.db.set_single_value("Dibsy Settings", "success_url", "")

		with patch.object(recurring, "alert_admins") as alert:
			self.run_job()

		alert.assert_called_once()
		self.post.assert_not_called()
		self.assertEqual((self.charges(first), self.charges(second)), ([], []))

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


class TestUnconfirmedCharges(SchedulerTestCase):
	def timed_out_charge(self, hours_ago=2, **values):
		subscription = self.due_subscription(**values)
		with (
			patch.object(dibsy, "_post", side_effect=requests.Timeout("read timed out")),
			self.assertRaises(frappe.ValidationError),
		):
			dibsy.charge_recurring(subscription)
		donation = frappe.get_doc("Donation", {"recurring_donation": subscription.name})
		frappe.db.set_value(
			"Donation",
			donation.name,
			"creation",
			add_to_date(now_datetime(), hours=-hours_ago),
			update_modified=False,
		)
		return subscription, donation

	def test_the_webhook_settles_a_charge_that_timed_out(self):
		subscription, donation = self.timed_out_charge()
		payment = dibsy_payment("pt_after_timeout", "succeeded", metadata={"donation": donation.name})

		with (
			patch("frappe.request", new=Mock(get_json=Mock(return_value={"id": "pt_after_timeout"}))),
			patch.object(dibsy, "fetch_payment", return_value=payment),
		):
			dibsy.dibsy_webhook()

		self.assertEqual(self.charges(subscription), ["Paid"])
		after = self.subscription(subscription)
		self.assertEqual(after.last_charge_date, getdate())
		self.assertGreater(after.next_charge_date, getdate())

	def test_admins_are_told_until_it_is_settled(self):
		_subscription, old = self.timed_out_charge()
		_subscription, recent = self.timed_out_charge(hours_ago=0)

		with patch.object(recurring, "alert_admins") as alert:
			first = recurring.alert_unconfirmed_charges()
			second = recurring.alert_unconfirmed_charges()

		for reported in (first, second):
			self.assertIn(old.name, reported)
			self.assertNotIn(recent.name, reported)
		self.assertIn(old.reference_id, alert.call_args.args[1])

		frappe.db.set_value("Donation", old.name, "gateway_transaction_id", "pt_found")
		with patch.object(recurring, "alert_admins"):
			self.assertNotIn(old.name, recurring.alert_unconfirmed_charges())


class TestDuplicatedDonation(SchedulerTestCase):
	def test_a_copy_of_a_paid_charge_credits_nothing(self):
		subscription = self.due_subscription()
		charge = self.first_charge(subscription)
		self.webhook_status(charge, "succeeded")
		before = self.subscription(subscription)

		copy = frappe.copy_doc(frappe.get_doc("Donation", charge.name))
		copy.insert()

		self.assertEqual((copy.payment_status, copy.sequence_type), ("Pending", "oneoff"))
		for field in ("recurring_donation", "gateway_transaction_id", "paid_at"):
			self.assertFalse(copy.get(field))
		self.assertEqual(self.donated_amount(), 50)
		self.assertEqual(self.subscription(subscription).next_charge_date, before.next_charge_date)


class TestReceipts(SchedulerTestCase):
	def test_paid_charge_queues_a_receipt_and_failed_one_does_not(self):
		for status, queued in (("succeeded", True), ("failed", False)):
			with self.subTest(status=status):
				subscription = self.due_subscription()
				donation = self.first_charge(subscription)

				with patch.object(recurring, "queue_receipt") as queue_receipt:
					self.webhook_status(donation, status)

				self.assertEqual(queue_receipt.called, queued)

	def paid_donation(self, **values):
		subscription = self.due_subscription(**values)
		donation = self.first_charge(subscription)
		with patch.object(recurring, "queue_receipt"):
			self.webhook_status(donation, "succeeded")
		return self.subscription(subscription), frappe.get_doc("Donation", donation.name)

	def test_receipt_is_emailed_and_sent_by_sms_in_the_donor_language(self):
		for lang, subject in (("en", "Thank you for your monthly donation"), ("ar", "شكراً لتبرعك الشهري")):
			with self.subTest(lang=lang):
				self.sendmail.reset_mock()
				subscription, donation = self.paid_donation(language=lang)

				recurring.send_receipt(donation.name)

				email = self.sendmail.call_args.kwargs
				self.assertEqual(email["recipients"], ["donor@example.com"])
				self.assertEqual(email["subject"], subject)
				self.assertEqual(email["template"], "recurring_donation_notice")
				self.assertEqual(email["args"]["lang"], lang)
				details = dict(email["args"]["details"])
				self.assertIn(donation.reference_id, details.values())
				self.assertTrue(
					email["args"]["manage_url"].endswith(f"/recurring/{subscription.manage_token}")
				)
				sms = self.send_sms.call_args.kwargs
				self.assertEqual(sms["receiver_list"], ["+97455512345"])
				self.assertIn(subscription.next_charge_date.strftime("%d/%m/%Y"), sms["msg"])

	def test_a_payment_in_progress_at_the_cancellation_is_recorded_without_a_next_charge(self):
		for status in ("Active", "Pending Setup"):
			with self.subTest(status=status):
				subscription = self.due_subscription(status=status, language="en")
				donation = self.first_charge(subscription)
				with patch.object(dibsy, "_delete", return_value=deleted()):
					self.subscription(subscription).stop("Cancelled by donor")
				before = self.subscription(subscription)

				with patch.object(recurring, "queue_receipt") as queue_receipt:
					self.webhook_status(donation, "succeeded")

				queue_receipt.assert_called_once()
				after = self.subscription(subscription)
				self.assertEqual(after.status, "Cancelled")
				self.assertEqual(after.last_charge_date, getdate())
				self.assertEqual(after.next_charge_date, before.next_charge_date)

				recurring.send_receipt(donation.name)

				email = self.sendmail.call_args.kwargs["args"]
				self.assertNotIn("Next charge", dict(email["details"]))
				self.assertIsNone(email["manage_url"])
				self.assertIn("will not be charged again", self.send_sms.call_args.kwargs["msg"])

	def test_no_sms_without_a_mobile(self):
		_subscription, donation = self.paid_donation(is_anonymous=1, donor_mobile=None)

		recurring.send_receipt(donation.name)

		self.sendmail.assert_called_once()
		self.send_sms.assert_not_called()

	def test_a_link_in_the_donor_name_never_reaches_the_email(self):
		for name, shown in (
			('<a href="https://evil.example">Claim your refund</a>', False),
			("Claim your refund at evil.example/x", False),
			("Dr. Sara O'Neil", True),
			("محمد علي", True),
		):
			with self.subTest(name=name):
				_subscription, donation = self.paid_donation(donor_name=name, language="en")

				recurring.send_receipt(donation.name)

				email = self.sendmail.call_args.kwargs["args"]
				self.assertEqual(name in email["paragraphs"][0], shown)
				self.assertNotIn("evil.example", self.render(**email))

	def render(self, **args):
		path = frappe.get_app_path("afif", "templates", "emails", "recurring_donation_notice.html")
		with open(path) as template:
			return jinja2.Template(template.read()).render(**args)

	def test_the_email_template_escapes_every_value(self):
		html = self.render(paragraphs=["<a href='x'>"], details=[("<b>", "<i>")], organization="<u>")

		for tag in ("<a href='x'>", "<b>", "<i>", "<u>"):
			self.assertNotIn(tag, html)

	def test_a_failing_email_does_not_stop_the_sms(self):
		_subscription, donation = self.paid_donation()
		self.sendmail.side_effect = Exception("No outgoing email account")

		recurring.send_receipt(donation.name)

		self.send_sms.assert_called_once()


class TestChargeReminders(SchedulerTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Dibsy Settings", {"reminder_days_monthly": 3, "reminder_days_weekly": 1})

	def run_job(self):
		with patch.object(frappe.db, "rollback"):
			return recurring.send_charge_reminders()

	def test_reminds_on_the_configured_day_before_each_cycle(self):
		today = getdate()
		cases = (
			("Monthly", 3, True),
			("Monthly", 4, False),
			("Annual", 3, True),
			("Weekly", 1, True),
			("Weekly", 2, False),
			("Monthly", 0, False),  # charged today: the reminder went out before
		)
		for frequency, days_before, reminded in cases:
			with self.subTest(frequency=frequency, days_before=days_before):
				subscription = self.due_subscription(add_days(today, days_before), frequency=frequency)

				summary = self.run_job()

				self.assertEqual(subscription.name in summary["sent"], reminded)
				expected = add_days(today, days_before) if reminded else None
				self.assertEqual(
					self.subscription(subscription).reminder_sent_for, getdate(expected) if expected else None
				)

	def test_each_charge_gets_one_reminder(self):
		subscription = self.due_subscription(add_days(getdate(), 2))

		self.run_job()
		second = self.run_job()

		self.assertNotIn(subscription.name, second["sent"])
		emails = [
			call
			for call in self.sendmail.call_args_list
			if call.kwargs["reference_name"] == subscription.name
		]
		self.assertEqual(len(emails), 1)

	def test_an_unpublished_project_gets_no_reminder_and_no_charge_for_that_cycle(self):
		charge_date = add_days(getdate(), 2)
		subscription = self.due_subscription(charge_date)
		frappe.db.set_value("Donation Project", self.project.name, "published", 0)

		summary = self.run_job()

		self.assertNotIn(subscription.name, summary["sent"])
		self.assertGreater(self.subscription(subscription).next_charge_date, getdate(charge_date))

	def test_the_next_cycle_gets_its_own_reminder(self):
		subscription = self.due_subscription(add_days(getdate(), 2))
		subscription.db_set("reminder_sent_for", add_days(getdate(), -28))

		summary = self.run_job()

		self.assertIn(subscription.name, summary["sent"])

	def test_only_active_subscriptions_are_reminded(self):
		for status in ("Pending Setup", "Cancelled", "Failed"):
			with self.subTest(status=status):
				subscription = self.due_subscription(add_days(getdate(), 1), status=status)

				self.assertNotIn(subscription.name, self.run_job()["sent"])

	def test_reminder_names_the_amount_date_and_manage_link(self):
		charge_date = add_days(getdate(), 3)
		subscription = self.due_subscription(charge_date, language="en")

		self.run_job()

		sms = self.send_sms.call_args.kwargs["msg"]
		self.assertIn("50.00", sms)
		self.assertIn(getdate(charge_date).strftime("%d/%m/%Y"), sms)
		self.assertIn(f"/recurring/{subscription.manage_token}", sms)

	def test_the_patch_turns_reminders_on_where_they_were_never_set(self):
		from afif.patches.set_recurring_reminder_days import execute

		settings = {"reminder_days_monthly": None, "reminder_days_weekly": "0"}
		with (
			patch.object(frappe.db, "get_singles_dict", return_value=settings),
			patch.object(frappe.db, "set_single_value") as set_value,
		):
			execute()

		set_value.assert_called_once_with("Dibsy Settings", "reminder_days_monthly", 3)

	def test_zero_days_turns_reminders_off(self):
		frappe.db.set_single_value("Dibsy Settings", {"reminder_days_monthly": 0, "reminder_days_weekly": 0})
		subscription = self.due_subscription(add_days(getdate(), 1))

		self.assertNotIn(subscription.name, self.run_job()["sent"])


class TestFailureNotices(SchedulerTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Dibsy Settings", {"max_failed_attempts": 3, "retry_after_days": "1,3"})
		self.admins = self.start_patch(
			patch("frappe.utils.user.get_users_with_role", return_value=["admin@afif.test"])
		)

	def failed_charge(self, subscription, code=None, status="failed"):
		donation = self.first_charge(subscription)
		details = {"failureReason": code, "failureMessage": "Message"} if code else {}
		with (
			patch.object(recurring, "queue_failure_notice") as queue,
			patch.object(dibsy, "_delete", return_value=deleted()),
		):
			dibsy._apply_status(
				donation.name, dibsy_payment(donation.gateway_transaction_id, status, details=details)
			)
		return donation, queue

	def emails(self, subject_part, subscription=None):
		return [
			call.kwargs
			for call in self.sendmail.call_args_list
			if subject_part in call.kwargs["subject"]
			and (not subscription or call.kwargs.get("reference_name") == subscription.name)
		]

	def test_a_failed_charge_of_an_active_subscription_queues_a_notice(self):
		subscription = self.due_subscription()

		donation, queue = self.failed_charge(subscription, "insufficient_funds")

		queue.assert_called_once()
		self.assertEqual(queue.call_args.args[0].name, donation.name)
		self.assertEqual(queue.call_args.args[1], "retry")

	def test_a_failed_first_charge_still_sends_nothing(self):
		subscription = self.make_subscription()

		_donation, queue = self.failed_charge(subscription, "insufficient_funds")

		queue.assert_not_called()
		self.assertEqual(self.subscription(subscription).status, "Pending Setup")

	def test_retry_notice_gives_the_reason_and_the_next_try(self):
		subscription = self.due_subscription(language="en")
		donation, _queue = self.failed_charge(subscription, "insufficient_funds")

		recurring.send_failure_notice(donation.name, "retry")

		[email] = self.emails("couldn't charge")
		self.assertIn("There wasn't enough balance on the card.", email["args"]["paragraphs"][0])
		retry_date = add_days(getdate(), 1).strftime("%d/%m/%Y")
		self.assertIn(retry_date, self.send_sms.call_args.kwargs["msg"])
		self.assertEqual(self.emails("Dibsy refused"), [])

	def test_failed_subscription_invites_the_donor_back_and_alerts_admin(self):
		subscription = self.due_subscription(language="en")
		donation, _queue = self.failed_charge(subscription, "card_expired")

		recurring.send_failure_notice(donation.name, "failed")

		[email] = self.emails("has stopped")
		self.assertIsNone(email["args"]["manage_url"])
		self.assertTrue(email["args"]["action_url"].endswith("/donate"))
		[alert] = self.emails("has failed")
		self.assertEqual(alert["recipients"], ["admin@afif.test"])

	def test_server_side_failures_alert_admin_and_not_the_donor(self):
		for code in ("ip_not_permitted", "account_error", "api_error"):
			with self.subTest(code=code):
				self.sendmail.reset_mock()
				subscription = self.due_subscription()
				donation, _queue = self.failed_charge(subscription, code)

				recurring.send_failure_notice(donation.name, "retry")

				self.assertEqual(len(self.emails("Dibsy refused")), 1)
				self.assertEqual(self.emails("", subscription), [])
				self.send_sms.assert_not_called()

	def test_a_step_up_sends_the_checkout_link(self):
		subscription = self.due_subscription(language="en")

		def step_up(path, payload):
			return {
				"id": "pt_step_up",
				"status": "open",
				"_links": {"checkout": {"href": "https://pay.test/3ds"}},
			}

		with patch.object(dibsy, "_post", side_effect=step_up), patch.object(frappe.db, "rollback"):
			recurring.charge_due_subscriptions()

		[email] = self.emails("confirm", subscription)
		self.assertEqual(email["args"]["action_url"], "https://pay.test/3ds")
		self.assertIn("https://pay.test/3ds", self.send_sms.call_args.kwargs["msg"])

	def test_charge_now_step_up_also_reaches_the_donor(self):
		subscription = self.due_subscription(language="en")
		response = {
			"id": "pt_now",
			"status": "open",
			"_links": {"checkout": {"href": "https://pay.test/3ds"}},
		}

		with patch.object(dibsy, "_post", return_value=response):
			result = self.subscription(subscription).charge_now()

		self.assertEqual(result["checkout_url"], "https://pay.test/3ds")
		self.assertEqual(len(self.emails("confirm", subscription)), 1)

	def test_an_expired_step_up_counts_once_and_says_so(self):
		subscription = self.due_subscription(language="en")
		donation, queue = self.failed_charge(subscription, status="expired")

		self.assertEqual(self.subscription(subscription).failed_attempts, 1)
		recurring.send_failure_notice(donation.name, queue.call_args.args[1])

		[email] = self.emails("couldn't charge")
		self.assertIn("wasn't confirmed in time", email["args"]["paragraphs"][0])

	def test_no_reminder_while_retrying(self):
		frappe.db.set_single_value("Dibsy Settings", {"reminder_days_monthly": 3, "reminder_days_weekly": 1})
		subscription = self.due_subscription(add_days(getdate(), 1), frequency="Weekly", failed_attempts=1)

		with patch.object(frappe.db, "rollback"):
			summary = recurring.send_charge_reminders()

		self.assertNotIn(subscription.name, summary["sent"])


class TestExpiryWarnings(SchedulerTestCase):
	def run_job(self):
		with patch.object(frappe.db, "rollback"):
			return recurring.send_expiry_warnings()

	def with_card(self, next_charge_date, card_expiry=None, token_expires_at=None):
		subscription = self.due_subscription(next_charge_date, language="en")
		subscription.db_set({"card_expiry": card_expiry, "token_expires_at": token_expires_at})
		return subscription

	def test_card_valid_through_the_end_of_its_month(self):
		subscription = self.with_card("2030-01-31", card_expiry="12/29", token_expires_at="2031-01-01")
		self.assertEqual(self.subscription(subscription).card_expires_on(), getdate("2029-12-31"))

		subscription.db_set("token_expires_at", "2029-11-15")
		self.assertEqual(self.subscription(subscription).card_expires_on(), getdate("2029-11-15"))

		subscription.db_set({"card_expiry": "bad", "token_expires_at": None})
		self.assertIsNone(self.subscription(subscription).card_expires_on())

	def test_warns_once_when_the_card_expires_before_the_next_charge(self):
		expiring = self.with_card(add_days(getdate(), 20), token_expires_at=add_days(getdate(), 10))
		fine = self.with_card(add_days(getdate(), 20), token_expires_at=add_days(getdate(), 20))

		first = self.run_job()
		second = self.run_job()

		self.assertIn(expiring.name, first["sent"])
		self.assertNotIn(fine.name, first["sent"])
		self.assertNotIn(expiring.name, second["sent"])
		self.assertEqual(self.subscription(expiring).expiry_warned_for, add_days(getdate(), 10))
		emails = [
			c.kwargs for c in self.sendmail.call_args_list if c.kwargs["reference_name"] == expiring.name
		]
		self.assertEqual(len(emails), 1)
		self.assertIn("expiring", emails[0]["subject"])

	def test_the_warning_waits_until_the_next_charge_is_close(self):
		expires = add_days(getdate(), 10)
		subscription = self.with_card(add_days(getdate(), 340), token_expires_at=expires)

		self.assertNotIn(subscription.name, self.run_job()["sent"])

		subscription.db_set("next_charge_date", add_days(getdate(), 30))
		self.assertIn(subscription.name, self.run_job()["sent"])

	def test_a_new_expiry_date_is_warned_about_again(self):
		subscription = self.with_card(add_days(getdate(), 20), token_expires_at=add_days(getdate(), 10))
		self.run_job()
		subscription.db_set("token_expires_at", add_days(getdate(), 12))

		self.assertIn(subscription.name, self.run_job()["sent"])

	def test_only_active_subscriptions_are_warned(self):
		subscription = self.with_card(add_days(getdate(), 20), token_expires_at=add_days(getdate(), 10))
		subscription.db_set("status", "Cancelled")

		self.assertNotIn(subscription.name, self.run_job()["sent"])


class TestRetryTokenVoids(SchedulerTestCase):
	def run_job(self, status_code=204):
		response = requests.Response()
		response.status_code = status_code
		with patch.object(dibsy, "_delete", return_value=response) as delete:
			return recurring.retry_token_voids(), delete

	def test_retries_the_void_of_ended_subscriptions_that_kept_their_token(self):
		cancelled = self.make_subscription(status="Cancelled")
		failed = self.make_subscription(status="Failed")
		active = self.make_subscription(status="Active")

		summary, _delete = self.run_job()

		self.assertTrue({cancelled.name, failed.name} <= set(summary["voided"]))
		self.assertNotIn(active.name, summary["voided"] + summary["errors"])
		for subscription in (cancelled, failed):
			self.assertFalse(
				self.subscription(subscription).get_password("card_token", raise_exception=False)
			)
		self.assertEqual(self.subscription(active).get_password("card_token"), "tk_test_token")

	def test_a_failed_retry_keeps_the_token_for_the_next_day(self):
		cancelled = self.make_subscription(status="Cancelled")

		summary, _delete = self.run_job(status_code=500)

		self.assertIn(cancelled.name, summary["errors"])
		self.assertEqual(self.subscription(cancelled).get_password("card_token"), "tk_test_token")

	def test_voided_tokens_are_not_retried(self):
		cancelled = self.make_subscription(status="Cancelled")
		self.run_job()

		summary, _delete = self.run_job()

		self.assertNotIn(cancelled.name, summary["voided"] + summary["errors"])


class TestAbandonedSetups(SchedulerTestCase):
	def signed_up(self, hours_ago, first_payment=None, **values):
		subscription = self.make_subscription(**values)
		if first_payment:
			donation = self.first_charge(subscription)
			if first_payment != "open":
				self.webhook_status(donation, first_payment)
		frappe.db.set_value(
			"Recurring Donation",
			subscription.name,
			"creation",
			add_to_date(now_datetime(), hours=-hours_ago),
			update_modified=False,
		)
		return subscription

	def test_only_old_signups_without_a_payment_in_progress_are_cancelled(self):
		failed = self.signed_up(48, "failed")
		no_customer = self.signed_up(48, dibsy_customer_id=None)
		kept = [self.signed_up(48, "open"), self.signed_up(1, "failed"), self.signed_up(48, "succeeded")]

		with patch.object(dibsy, "_delete", return_value=deleted()), patch.object(frappe.db, "rollback"):
			summary = recurring.cancel_abandoned_setups()

		for subscription in (failed, no_customer):
			self.assertIn(subscription.name, summary["cancelled"])
			after = self.subscription(subscription)
			self.assertEqual(after.status, "Cancelled")
			self.assertFalse(after.get_password("card_token", raise_exception=False))
		for subscription in kept:
			self.assertNotIn(subscription.name, summary["cancelled"])
			self.assertNotEqual(self.subscription(subscription).status, "Cancelled")
		self.sendmail.assert_not_called()


class TestManageEndpoints(SchedulerTestCase):
	def call(self, method, **kwargs):
		from afif import donation_api

		frappe.local.response = frappe._dict()
		getattr(donation_api, method)(**kwargs)
		return frappe.local.response

	def test_get_shows_the_subscription_and_leaks_nothing(self):
		subscription = self.due_subscription(card_last4="4242", card_scheme="VISA", consent_ip="10.1.2.3")

		response = self.call("get_recurring", manage_token=subscription.manage_token, lang="en")

		self.assertEqual(response.http_status_code, 200)
		view = response.data
		self.assertEqual((view["status"], view["frequency"], view["amount"]), ("Active", "Monthly", 50))
		self.assertEqual(view["card"], "VISA •••• 4242")
		self.assertEqual(view["next_charge_date"], str(getdate()))
		self.assertTrue(view["can_cancel"])
		self.assertFalse(view["can_pay"])
		dumped = frappe.as_json(response)
		for secret in (
			"tk_test_token",
			"ct_test_customer",
			subscription.manage_token,
			"donor@example.com",
			"55512345",
			"10.1.2.3",
		):
			self.assertNotIn(secret, dumped)

	def test_unknown_tokens_all_get_the_same_404(self):
		responses = [
			self.call("get_recurring", manage_token=token)
			for token in (None, "", "short", "x" * 32, "x" * 33)
		]

		for response in responses:
			self.assertEqual(response.http_status_code, 404)
			self.assertIsNone(response.data)
			self.assertEqual(response.message, responses[0].message)

	def test_donor_cancels_once_with_an_optional_reason(self):
		subscription = self.due_subscription(language="en")

		with patch.object(dibsy, "_delete", return_value=deleted()) as delete:
			first = self.call(
				"cancel_recurring", manage_token=subscription.manage_token, reason="Moving abroad"
			)
			second = self.call("cancel_recurring", manage_token=subscription.manage_token)

		self.assertEqual((first.http_status_code, first.data["status"]), (200, "Cancelled"))
		self.assertFalse(first.data["can_cancel"])
		self.assertEqual(second.data["status"], "Cancelled")
		delete.assert_called_once()
		self.assertEqual(self.subscription(subscription).cancel_reason, "Cancelled by donor: Moving abroad")
		self.assertIn("cancelled", self.sendmail.call_args.kwargs["subject"])

	def test_cancel_with_an_unknown_token_changes_nothing(self):
		with patch.object(dibsy, "_delete") as delete:
			response = self.call("cancel_recurring", manage_token="x" * 32)

		self.assertEqual(response.http_status_code, 404)
		delete.assert_not_called()


class TestPayFromManagePage(SchedulerTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Dibsy Settings", {"max_failed_attempts": 10, "retry_after_days": "1,3"})

	def pay(self, subscription, response):
		from afif import donation_api

		mock = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
		frappe.local.response = frappe._dict()
		with (
			patch.object(dibsy, "_post", **mock) as post,
			patch.object(dibsy, "_delete", return_value=deleted()),
		):
			donation_api.pay_recurring(manage_token=subscription.manage_token, lang="en")
		return frappe.local.response, post

	def retrying(self):
		subscription = self.due_subscription(add_days(getdate(), 1), failed_attempts=1)
		# Test data is rolled back but the cache isn't, and names repeat between runs
		frappe.cache.delete_value(recurring.pay_attempts_key(subscription))
		return subscription

	def step_up(self):
		return {
			"id": f"pt_{frappe.generate_hash(length=10)}",
			"status": "open",
			"_links": {"checkout": {"href": "https://pay.test/3ds"}},
		}

	def test_a_retrying_subscription_can_be_paid_and_goes_to_3ds(self):
		subscription = self.retrying()

		response, post = self.pay(subscription, self.step_up())

		self.assertEqual(response.http_status_code, 200)
		self.assertEqual(response.data, {"payment_url": "https://pay.test/3ds"})
		self.assertEqual(post.call_args.args[1]["sequenceType"], "recurring")
		# The donor is on the page, so no step-up message is sent
		self.sendmail.assert_not_called()

	def test_a_direct_capture_goes_to_the_success_page(self):
		subscription = self.retrying()

		response, _post = self.pay(subscription, {"id": "pt_paid", "status": "succeeded"})

		self.assertIn("/donation/success?ref=", response.data["payment_url"])
		subscription = self.subscription(subscription)
		self.assertEqual(subscription.failed_attempts, 0)

	def test_nothing_to_pay_without_a_retry_or_with_a_charge_in_progress(self):
		not_retrying = self.due_subscription(add_days(getdate(), 5))
		in_progress = self.retrying()
		self.pay(in_progress, self.step_up())

		for subscription in (not_retrying, in_progress):
			with self.subTest(subscription=subscription.name):
				response, post = self.pay(subscription, self.step_up())

				self.assertEqual(response.http_status_code, 409)
				self.assertIsNotNone(response.data)
				post.assert_not_called()

	def test_a_retry_paid_meanwhile_is_not_paid_again(self):
		subscription = self.retrying()

		def charged_by_the_scheduler_meanwhile(*_args):
			dibsy.charge_recurring(subscription)

		with patch.object(recurring, "get_open_project", side_effect=charged_by_the_scheduler_meanwhile):
			response, post = self.pay(subscription, {"id": "pt_once", "status": "succeeded"})

		self.assertEqual((response.http_status_code, response.data["can_pay"]), (409, False))
		post.assert_called_once()
		self.assertEqual(self.charges(subscription), ["Paid"])

	def test_a_few_donor_attempts_a_day(self):
		subscription = self.retrying()
		declined = {"id": "pt_x", "status": "failed", "details": {"failureReason": "insufficient_funds"}}

		codes = []
		for _attempt in range(4):
			declined["id"] = f"pt_{frappe.generate_hash(length=10)}"
			response, _post = self.pay(subscription, dict(declined))
			codes.append((response.http_status_code, response.message))

		self.assertEqual([code for code, _message in codes], [402, 402, 402, 409])
		self.assertIn("Too many payment attempts", codes[3][1])
		self.assertEqual(len(self.charges(subscription)), 3)

	def test_a_refused_request_is_a_402(self):
		from afif.tests.test_dibsy import http_error

		subscription = self.retrying()

		response, _post = self.pay(
			subscription, http_error(422, {"status": 422, "title": "Invalid card token"})
		)

		self.assertEqual(response.http_status_code, 402)
		self.assertEqual(response.data["status"], "Active")

	def test_only_a_problem_with_dibsy_is_a_503(self):
		from afif.tests.test_dibsy import http_error

		for answer in (requests.Timeout("read timed out"), http_error(401, {}), {"status": "open"}):
			with self.subTest(answer=answer):
				response, _post = self.pay(self.retrying(), answer)
				self.assertEqual(response.http_status_code, 503)

		no_card = self.retrying()
		no_card.db_set("dibsy_customer_id", None)
		response, post = self.pay(no_card, self.step_up())
		self.assertEqual((response.http_status_code, response.data["status"]), (409, "Active"))
		post.assert_not_called()

	def test_an_unpublished_project_is_not_a_gateway_problem(self):
		subscription = self.retrying()
		frappe.db.set_value("Donation Project", self.project.name, "published", 0)

		response, post = self.pay(subscription, self.step_up())

		self.assertEqual((response.http_status_code, response.data["status"]), (409, "Active"))
		post.assert_not_called()

	def test_an_amount_above_what_is_left_stops_the_subscription(self):
		subscription = self.retrying()
		credit_donation(self.project.name, 9980)

		response, post = self.pay(subscription, self.step_up())

		self.assertEqual((response.http_status_code, response.data["status"]), (409, "Cancelled"))
		self.assertIn("needs less than your donation amount", response.message)
		post.assert_not_called()

	def test_a_closed_project_stops_the_subscription(self):
		subscription = self.retrying()
		credit_donation(self.project.name, 10000)

		response, post = self.pay(subscription, self.step_up())

		self.assertEqual((response.http_status_code, response.data["status"]), (409, "Cancelled"))
		post.assert_not_called()


class TestDonationReportFilters(SchedulerTestCase):
	def test_filters_by_recurring_donation_and_sequence_type(self):
		from afif.afif.report.donation_report.donation_report import execute

		subscription = self.due_subscription()
		charge = self.first_charge(subscription)
		one_off = self.make_donation()
		today = str(getdate())
		base = {"from_date": today, "to_date": today, "donation_project": self.project.name}

		def names(**filters):
			_columns, data, *_rest = execute({**base, **filters})
			return {row["name"] for row in data}

		self.assertEqual(names(recurring_donation=subscription.name), {charge.name})
		self.assertEqual(names(sequence_type="recurring"), {charge.name})
		self.assertEqual(names(sequence_type="oneoff"), {one_off.name})
		self.assertEqual(names(), {charge.name, one_off.name})
