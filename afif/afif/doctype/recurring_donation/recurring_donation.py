# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from afif.afif.doctype.donation.donation import Donation

RECURRING_FREQUENCIES = ("Weekly", "Monthly", "Annual")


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
