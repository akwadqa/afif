# Copyright (c) 2026, Akwad and contributors
# For license information, please see license.txt

import os
import re

import frappe
from frappe import _

from afif.patches.make_beneficiary_documents_private import COMMENT_ARROW, COMMENT_PREFIX, DOCUMENT_DOCTYPES

CONVERTED = "Converted by patch"
STILL_PUBLIC = "Still public"
PRIVATE_OTHER = "Private (not by patch)"
RESULTS = (CONVERTED, STILL_PUBLIC, PRIVATE_OTHER)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if filters.attached_to_doctype and filters.attached_to_doctype not in DOCUMENT_DOCTYPES:
		frappe.throw(_("Document Type must be one of: {0}").format(", ".join(DOCUMENT_DOCTYPES)))

	rows = get_rows(filters)
	return get_columns(), rows, None, None, get_summary(rows)


def get_rows(filters):
	files = get_files(filters)
	patch_comments = get_patch_comments()

	rows = []
	for file in files:
		comment = patch_comments.get(file.name)
		file.result = get_result(file, comment)
		if filters.result and file.result != filters.result:
			continue

		file.old_url = get_old_url(comment)
		file.disk = get_disk_status(file)
		rows.append(file)
	return rows


def get_files(filters):
	file = frappe.qb.DocType("File")
	registration = frappe.qb.DocType("Beneficiaries Registration")
	doctypes = [filters.attached_to_doctype] if filters.attached_to_doctype else DOCUMENT_DOCTYPES

	query = (
		frappe.qb.from_(file)
		.left_join(registration)
		.on(
			(file.attached_to_doctype == "Beneficiaries Registration")
			& (file.attached_to_name == registration.name)
		)
		.select(
			file.name,
			file.attached_to_doctype,
			file.attached_to_name,
			file.attached_to_field,
			registration.workflow_state.as_("registration_status"),
			file.is_private,
			file.file_url,
			file.modified,
		)
		.where(file.attached_to_doctype.isin(doctypes))
		.orderby(file.modified, order=frappe.qb.desc)
	)
	if filters.changed_since:
		query = query.where(file.modified >= filters.changed_since)

	return query.run(as_dict=True)


def get_patch_comments():
	"""Map each File to the 'old → new' text of its patch comment."""
	comments = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "File",
			"comment_type": "Info",
			"content": ["like", f"{COMMENT_PREFIX}%"],
		},
		fields=["reference_name", "content"],
		order_by="creation asc",
	)
	return {comment.reference_name: comment.content.removeprefix(COMMENT_PREFIX) for comment in comments}


def get_old_url(comment):
	if not comment:
		return None
	# Comments from the first version of the patch used "->", which Frappe stored escaped.
	return re.split(rf"{re.escape(COMMENT_ARROW)}| -&gt; | -> ", comment, maxsplit=1)[0]


def get_result(file, comment):
	if comment:
		return CONVERTED
	return PRIVATE_OTHER if file.is_private else STILL_PUBLIC


def get_disk_status(file):
	if not file.file_url or not file.file_url.startswith(("/files/", "/private/files/")):
		return _("Remote")

	folder = "private" if file.is_private else "public"
	path = frappe.get_site_path(folder, "files", file.file_url.rsplit("/", 1)[-1])
	return _("Found") if os.path.exists(path) else _("Missing")


def get_columns():
	return [
		{"label": _("File"), "fieldname": "name", "fieldtype": "Link", "options": "File", "width": 160},
		{"label": _("Document Type"), "fieldname": "attached_to_doctype", "fieldtype": "Link", "options": "DocType", "width": 170},
		{"label": _("Document"), "fieldname": "attached_to_name", "fieldtype": "Dynamic Link", "options": "attached_to_doctype", "width": 150},
		{"label": _("Field"), "fieldname": "attached_to_field", "fieldtype": "Data", "width": 160},
		{"label": _("Registration Status"), "fieldname": "registration_status", "fieldtype": "Data", "width": 140},
		{"label": _("Private"), "fieldname": "is_private", "fieldtype": "Check", "width": 70},
		{"label": _("Result"), "fieldname": "result", "fieldtype": "Data", "width": 160},
		{"label": _("Old URL"), "fieldname": "old_url", "fieldtype": "Data", "width": 260},
		{"label": _("Current URL"), "fieldname": "file_url", "fieldtype": "Data", "width": 260},
		{"label": _("Disk"), "fieldname": "disk", "fieldtype": "Data", "width": 80},
		{"label": _("Modified"), "fieldname": "modified", "fieldtype": "Datetime", "width": 160},
	]


def get_summary(rows):
	indicators = {CONVERTED: "green", STILL_PUBLIC: "red", PRIVATE_OTHER: "blue"}
	return [
		{
			"value": sum(1 for row in rows if row.result == result),
			"label": _(result),
			"datatype": "Int",
			"indicator": indicators[result],
		}
		for result in RESULTS
	]
