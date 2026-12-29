# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

import datetime

from dateutil.relativedelta import relativedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, getdate, now_datetime
from frappe.utils.password import remove_encrypted_password

from afif import dibsy
from afif.afif.doctype.donation.donation import Donation
from afif.afif.doctype.donation_project.donation_project import get_open_project

RECURRING_FREQUENCIES = ("Weekly", "Monthly", "Annual")

# Dibsy failure codes the same card will never get past: the donor must subscribe again
PERMANENT_FAILURES = ("card_expired", "invalid_card_number", "possible_fraud", "invalid_cvv")
# About our Dibsy account or server, so every other charge would be refused too
ACCOUNT_FAILURES = ("ip_not_permitted", "account_error")
# About our side, not the donor's card: retried without counting against the donor, and admin is told
SERVER_FAILURES = (*ACCOUNT_FAILURES, "api_error")

ENDED_STATUSES = ("Cancelled", "Failed")

# Shortest length of each cycle, to start the search for the next due date close to it
MIN_CYCLE_DAYS = {"Weekly": 7, "Monthly": 28, "Annual": 365}


def due_date(anchor, frequency, cycle):
	"""
	The due date `cycle` cycles after the anchor. Computed from the anchor every time, so it never
	drifts: relativedelta keeps the anchor's day and uses the last day of shorter months
	(Jan 31 -> Feb 28 -> Mar 31), and Feb 29 -> Feb 28 in years that are not leap years.
	"""
	anchor = getdate(anchor)
	if frequency == "Weekly":
		return anchor + relativedelta(weeks=cycle)
	if frequency == "Monthly":
		return anchor + relativedelta(months=cycle)
	if frequency == "Annual":
		return anchor + relativedelta(years=cycle)
	frappe.throw(_("Unsupported donation frequency"))


def next_due_date_after(anchor, frequency, day):
	"""The first due date strictly after `day`; cycle 0 (the anchor) is the first charge itself."""
	anchor, day = getdate(anchor), getdate(day)
	cycle = max(1, (day - anchor).days // MIN_CYCLE_DAYS[frequency])
	# The estimate never overshoots: step back while the previous cycle is still after `day`
	while cycle > 1 and due_date(anchor, frequency, cycle - 1) > day:
		cycle -= 1
	while due_date(anchor, frequency, cycle) <= day:
		cycle += 1
	return due_date(anchor, frequency, cycle)


class RecurringDonation(Document):
	def before_insert(self):
		# Secret for the donor's manage link (phase 4); unique, so a guessed link can't reach another donor
		self.manage_token = frappe.generate_hash(length=32)
		self.status = "Pending Setup"

	def validate(self):
		if frappe.utils.flt(self.amount) <= 0:
			frappe.throw(_("Amount must be greater than zero"))
		self.donor_name = (self.donor_name or "").strip()
		self.donor_email = (self.donor_email or "").strip()
		self.donor_mobile = Donation.normalize_mobile(self.donor_mobile)
		# Each charge creates a Donation, which needs a mobile unless the donor is a benefactor
		if not self.is_anonymous and not self.donor_mobile:
			frappe.throw(
				_("Please enter {0}, or mark the donation as Benefactor.").format(_("Donor Mobile")),
				frappe.MandatoryError,
			)
		if not self.currency:
			self.currency = frappe.get_single("Dibsy Settings").get_currency()

	def on_update(self):
		if self.status in ENDED_STATUSES and self.has_value_changed("status"):
			from afif.recurring import queue_token_void

			queue_token_void(self)

	@frappe.whitelist()
	def charge_now(self):
		"""Charge the saved card once, by hand: the tracer bullet for the scheduler in phase 2."""
		frappe.only_for("System Manager")
		if self.status != "Active":
			frappe.throw(_("Only an active recurring donation can be charged."))
		get_open_project(self.donation_project, self.amount)
		from afif.recurring import after_charge

		charge = dibsy.charge_recurring(self)
		after_charge(self, charge)
		return charge

	@frappe.whitelist()
	def cancel_now(self, reason):
		"""Desk's Cancel button."""
		frappe.only_for("System Manager")
		reason = (reason or "").strip()
		if not reason:
			frappe.throw(_("Please enter the reason for cancelling."), frappe.MandatoryError)
		return self.cancel_subscription(reason)

	def cancel_subscription(self, reason):
		"""
		Cancel at the request of an admin or the donor, and confirm it to the donor. Returns False when
		the subscription had already ended (Failed or Cancelled), so cancelling twice changes nothing.
		"""
		if not self.stop(reason):
			return False
		from afif.recurring import notify

		notify(self, "cancelled")
		return True

	def stop(self, reason):
		"""
		Cancel the subscription, so it can never be charged again. Its card token is voided once that is
		saved (on_update): a void can't be undone, so it must not happen when the cancellation fails.
		Returns False when the subscription had already ended.
		"""
		# Locked and read again: a charge result saved since this copy was loaded would refuse the save
		current = frappe.get_doc(self.doctype, self.name, for_update=True)
		if current.status in ENDED_STATUSES:
			return False
		current.status = "Cancelled"
		current.cancelled_at = now_datetime()
		current.cancel_reason = reason
		current.save(ignore_permissions=True)
		self.reload()
		return True

	def void_card_token(self):
		"""
		Void the token at Dibsy. Returns False, and keeps the token for another try, when Dibsy can't.
		"""
		try:
			voided = dibsy.void_card_token(self)
		except Exception:
			frappe.log_error(
				title=f"Dibsy card token void failed for {self.name}",
				message=dibsy.without_card_token(frappe.get_traceback()),
			)
			return False
		if voided:
			remove_encrypted_password(self.doctype, self.name, "card_token")
			# The column only holds the mask; cleared so Desk shows that no token is kept
			self.db_set("card_token", None, update_modified=False)
		return voided

	def on_charge_result(self, donation):
		"""Called when one of this subscription's Donations becomes Paid or Failed."""
		if donation.payment_status == "Failed" and not self.is_latest_charge(donation):
			# A late result for an older charge must not undo what a newer charge decided
			return
		if donation.payment_status == "Paid":
			charge_date = getdate(donation.paid_at)
			if self.status == "Pending Setup":
				# The first charge passed 3-D Secure, which validates the card token for later charges
				self.status = "Active"
				self.start_date = charge_date
				self.update_card_details()
			self.last_charge_date = charge_date
			from afif.recurring import queue_receipt

			queue_receipt(donation)
			if self.status in ENDED_STATUSES:
				# Paid through a checkout opened before the end: recorded, but nothing is charged after it
				self.save(ignore_permissions=True)
				return
			# The charge paid for the cycle due on next_charge_date, even if it was paid late or early,
			# so the next one is the cycle after both; missed cycles are skipped, never charged together
			paid_through = max(charge_date, getdate(self.next_charge_date or charge_date))
			self.next_charge_date = next_due_date_after(self.start_date, self.frequency, paid_through)
			self.failed_attempts = 0
			self.last_failure_reason = None
		elif donation.payment_status == "Failed":
			self.last_failure_reason = donation.failure_reason
			# A failed first charge leaves the subscription in Pending Setup, so it is never charged again
			if self.status == "Active":
				from afif.recurring import queue_failure_notice

				queue_failure_notice(donation, self.apply_failure(donation.failure_code))
		self.save(ignore_permissions=True)

	def skip_cycle(self):
		"""Leave out the cycle that is due and wait for the next one, which gets its own reminder."""
		skipped_through = max(getdate(), getdate(self.next_charge_date))
		self.db_set(
			{
				"next_charge_date": next_due_date_after(self.start_date, self.frequency, skipped_through),
				"failed_attempts": 0,
			}
		)

	def is_latest_charge(self, donation):
		latest = frappe.get_all(
			"Donation",
			filters={"recurring_donation": self.name},
			order_by="creation desc",
			limit=1,
			pluck="name",
		)
		return not latest or latest[0] == donation.name

	def apply_failure(self, code):
		"""
		Decide what follows a failed charge, by Dibsy's failure code: fail at once, or try again after
		the configured days until too many charges in a row have failed. Returns what was decided.
		Failed is final: the donor subscribes again with a new card.
		"""
		settings = frappe.get_single("Dibsy Settings")
		code = code or ""
		if code in PERMANENT_FAILURES:
			self.status = "Failed"
			return "failed"
		if not cint(self.failed_attempts) and getdate(self.next_charge_date) > getdate():
			# Charge now, before the due date: a retry before that date wouldn't pay for the cycle, so
			# the donor would be charged again on it. The scheduled charge is the next try.
			return "retry"
		if code in SERVER_FAILURES:
			self.next_charge_date = add_days(getdate(), 1)
			return "retry"

		self.failed_attempts = cint(self.failed_attempts) + 1
		if self.failed_attempts >= settings.get_max_failed_attempts():
			self.status = "Failed"
			return "failed"
		delays = settings.get_retry_after_days()
		self.next_charge_date = add_days(getdate(), delays[min(self.failed_attempts, len(delays)) - 1])
		return "retry"

	def card_expires_on(self):
		"""
		The last day the saved card can be charged: the card expiry (MM/YY, valid through the end of
		that month) or the token expiry, whichever comes first. None when neither is known.
		"""
		dates = []
		try:
			month, year = (int(part) for part in (self.card_expiry or "").strip().split("/"))
			dates.append(datetime.date(2000 + year, month, 1) + relativedelta(months=1, days=-1))
		except ValueError:
			pass
		if self.token_expires_at:
			dates.append(getdate(self.token_expires_at))
		return min(dates) if dates else None

	def update_card_details(self):
		"""Copy the card's display details from Dibsy. Never fails the charge: they are for display only."""
		try:
			card_token = self.get_password("card_token", raise_exception=False)
			tokens = dibsy.list_card_tokens(self.dibsy_customer_id)
			token = next((t for t in tokens if t.get("id") == card_token), None)
			if not token:
				frappe.log_error(
					title=f"Dibsy card token not listed for {self.name}",
					message=f"{len(tokens)} other card(s) listed for {self.dibsy_customer_id}",
				)
				return
			self.card_scheme = token.get("cardScheme")
			self.card_last4 = token.get("cardLast4")
			self.card_expiry = token.get("expiry")
			# expiresAt is an ISO timestamp; only the date matters for expiry warnings
			self.token_expires_at = getdate(token["expiresAt"][:10]) if token.get("expiresAt") else None
		except Exception:
			frappe.log_error(
				title=f"Dibsy card details failed for {self.name}", message=frappe.get_traceback()
			)
