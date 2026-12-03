// Copyright (c) 2026, Akwad and contributors
// For license information, please see license.txt

// No top-level const/let: Frappe can evaluate this script more than once per page.
frappe.query_reports["Beneficiary Document Privacy"] = {
	filters: [
		{
			fieldname: "attached_to_doctype",
			label: __("Document Type"),
			fieldtype: "Select",
			options: ["", "Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document"],
		},
		{
			fieldname: "result",
			label: __("Result"),
			fieldtype: "Select",
			options: ["", "Converted by patch", "Still public", "Private (not by patch)"],
		},
		{
			fieldname: "changed_since",
			label: __("Changed Since"),
			fieldtype: "Datetime",
		},
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "result" && data) {
			const colors = { "Still public": "red", "Converted by patch": "green" };
			const color = colors[data.result];
			if (color) value = `<span class="indicator-pill ${color}">${value}</span>`;
		}
		return value;
	},
};
