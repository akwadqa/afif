import frappe

DEFAULTS = {"reminder_days_monthly": 3, "reminder_days_weekly": 1}


def execute():
	# A new field's default isn't applied to settings that were already saved, and an empty value
	# means 0: no reminder before a charge
	saved = frappe.db.get_singles_dict("Dibsy Settings")
	for field, days in DEFAULTS.items():
		if saved.get(field) in (None, ""):
			frappe.db.set_single_value("Dibsy Settings", field, days)
