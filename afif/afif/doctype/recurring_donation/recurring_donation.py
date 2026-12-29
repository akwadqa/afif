# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

from dateutil.relativedelta import relativedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime
from frappe.utils.password import remove_encrypted_password

from afif import dibsy
from afif.afif.doctype.donation.donation import Donation
from afif.afif.doctype.donation_project.donation_project import get_open_project

RECURRING_FREQUENCIES = ("Weekly", "Monthly", "Annual")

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

	@frappe.whitelist()
	def charge_now(self):
		"""Charge the saved card once, by hand: the tracer bullet for the scheduler in phase 2."""
		frappe.only_for("System Manager")
		if self.status != "Active":
			frappe.throw(_("Only an active recurring donation can be charged."))
		get_open_project(self.donation_project, self.amount)
		return dibsy.charge_recurring(self)

	def stop(self, reason):
		"""
		Cancel the subscription and void its card token at Dibsy, so it can never be charged again.
		If Dibsy can't void it, the subscription is still cancelled (the scheduler only charges Active
		ones) and the token is kept, so the void can be tried again.
		"""
		if self.status == "Cancelled":
			return
		try:
			voided = dibsy.void_card_token(self)
		except Exception:
			voided = False
			frappe.log_error(
				title=f"Dibsy card token void failed for {self.name}", message=frappe.get_traceback()
			)
		if voided:
			remove_encrypted_password(self.doctype, self.name, "card_token")
		self.status = "Cancelled"
		self.cancelled_at = now_datetime()
		self.cancel_reason = reason
		self.save(ignore_permissions=True)

	def on_charge_result(self, donation):
		"""Called when one of this subscription's Donations becomes Paid or Failed."""
		if donation.payment_status == "Paid":
			charge_date = getdate(donation.paid_at)
			if self.status == "Pending Setup":
				# The first charge passed 3-D Secure, which validates the card token for later charges
				self.status = "Active"
				self.start_date = charge_date
				self.update_card_details()
			self.last_charge_date = charge_date
			# The charge paid for the cycle due on next_charge_date, even if it was paid late or early,
			# so the next one is the cycle after both; missed cycles are skipped, never charged together
			paid_through = max(charge_date, getdate(self.next_charge_date or charge_date))
			self.next_charge_date = next_due_date_after(self.start_date, self.frequency, paid_through)
			from afif.recurring import queue_receipt

			queue_receipt(donation)
			self.failed_attempts = 0
			self.last_failure_reason = None
		elif donation.payment_status == "Failed":
			# A failed first charge leaves the subscription in Pending Setup, so it is never charged again.
			# Retries and the Failed status come with phase 3.
			self.last_failure_reason = donation.failure_reason
		self.save(ignore_permissions=True)

	def update_card_details(self):
		"""Copy the card's display details from Dibsy. Never fails the charge: they are for display only."""
		try:
			card_token = self.get_password("card_token", raise_exception=False)
			tokens = dibsy.list_card_tokens(self.dibsy_customer_id)
			token = next((t for t in tokens if t.get("id") == card_token), None)
			if not token:
				frappe.log_error(title=f"Dibsy card token not listed for {self.name}", message=str(tokens))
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
