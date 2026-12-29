// Copyright (c) 2026, Akwad and contributors
// For license information, please see license.txt

// No top-level const/let: Frappe can evaluate this script more than once per page.
frappe.listview_settings["Recurring Donation"] = {
	add_fields: ["status", "failed_attempts"],
	get_indicator(doc) {
		// An active donation that is being retried is shown apart, so admins can follow it before it fails
		if (doc.status === "Active" && doc.failed_attempts > 0) {
			return [__("Retrying"), "yellow", "status,=,Active|failed_attempts,>,0"]
		}
		const colors = {
			"Pending Setup": "orange",
			Active: "green",
			Failed: "red",
			Cancelled: "gray",
		}
		return [
			__(doc.status),
			colors[doc.status] || "gray",
			`status,=,${doc.status}`,
		]
	},
}
