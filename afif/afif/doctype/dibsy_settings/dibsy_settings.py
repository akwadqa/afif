# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


# Every visitor receives the public key, so anything else saved in its field must never be sent
PUBLIC_KEY_PREFIX = "pk_"


class DibsySettings(Document):
	def validate(self):
		self.get_retry_after_days()
		self.validate_public_key()

	def validate_public_key(self):
		if frappe.utils.cint(self.enable_recurring) and not self.get_public_key():
			frappe.throw(
				_("Recurring donations need the Dibsy public key, which starts with {0}, in {1}.").format(
					PUBLIC_KEY_PREFIX, _(self.meta.get_label(self.get_public_key_field()))
				)
			)

	def is_live(self):
		return self.environment == "Production"

	def get_base_url(self):
		url = (self.production_api_base_url if self.is_live() else self.test_api_base_url) or ""
		url = url.strip().rstrip("/")
		if not url:
			frappe.throw(_("Missing Dibsy API Base URL for the {0} environment.").format(self.environment))
		return url

	def get_secret_key(self):
		fieldname = "production_secret_key" if self.is_live() else "test_secret_key"
		key = (self.get_password(fieldname, raise_exception=False) or "").strip()
		if not key:
			frappe.throw(_("Missing Dibsy Secret Key for the {0} environment.").format(self.environment))
		return key

	def get_public_key(self):
		"""
		The Dibsy.JS public key, kept in the API key fields. Public by design: the card form needs it.
		Empty when the field holds something else, such as a secret key saved there by mistake.
		"""
		key = (self.get_password(self.get_public_key_field(), raise_exception=False) or "").strip()
		return key if key.startswith(PUBLIC_KEY_PREFIX) else ""

	def get_public_key_field(self):
		return "production_api_key" if self.is_live() else "test_api_key"

	def is_recurring_enabled(self):
		return bool(int(self.is_enabled or 0) and int(self.enable_recurring or 0) and self.get_public_key())

	def get_reminder_days(self, frequency):
		"""Days before a charge that the donor is reminded; 0 means no reminder."""
		days = self.reminder_days_weekly if frequency == "Weekly" else self.reminder_days_monthly
		return max(0, frappe.utils.cint(days))

	def get_max_failed_attempts(self):
		return max(1, frappe.utils.cint(self.max_failed_attempts) or 3)

	def get_retry_after_days(self):
		"""Days to wait after the 1st, 2nd, ... failed charge; the last value repeats."""
		raw = (self.retry_after_days or "").strip() or "1,3"
		try:
			days = [int(part) for part in raw.split(",") if part.strip()]
		except ValueError:
			days = []
		if not days or any(day < 1 for day in days):
			frappe.throw(_("Retry After Days must be whole numbers of days, at least 1, e.g. 1,3"))
		return days

	def get_alert_role(self):
		return self.recurring_alert_role or "System Manager"

	def get_merchant_id(self):
		merchant_id = (self.production_merchant_id if self.is_live() else self.test_merchant_id) or ""
		return merchant_id.strip()

	def get_currency(self):
		return (self.default_currency or "QAR").strip() or "QAR"

	def get_organization(self):
		return (self.organization or "").strip()

	def get_organization_ar(self):
		return (self.organization_ar or "").strip()

	def get_organization_full_ar(self):
		return (self.organization_full_ar or "").strip()

	def get_license_number(self):
		return (self.license_number or "").strip()

	def get_event_type(self):
		return (self.event_type or "AFIFI_DONATION").strip() or "AFIFI_DONATION"

	def get_headers(self):
		return {
			"Authorization": f"Bearer {self.get_secret_key()}",
			"Content-Type": "application/json",
		}
