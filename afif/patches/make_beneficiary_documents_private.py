import os

import frappe

DOCUMENT_DOCTYPES = ["Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document"]
ATTACH_FIELDTYPES = ("Attach", "Attach Image")
# The report reads this comment to show what the patch changed.
COMMENT_PREFIX = "Made private by patch: "


def execute():
	"""Make the public documents of beneficiaries private.

	Saving a File with is_private set moves it on disk and updates its URL everywhere it is used.
	The attached document keeps its modified date, so list views keep their order.
	A public file whose name is already taken in the private folder gets the ID of its document added
	to the name first, for example 'scan - SA-1234-2024.png'.
	Each converted File gets a comment with its old and new URL. A file that cannot be moved
	(missing, or a disk error) is left as it was, reported and skipped, so one bad file does not
	stop the migration. Run again after fixing it.
	"""
	converted = 0
	failed = []

	for name in frappe.get_all(
		"File", filters={"is_private": 0, "attached_to_doctype": ["in", DOCUMENT_DOCTYPES]}, pluck="name"
	):
		# An earlier File that shares the same file_url may have converted this one already.
		file = frappe.get_doc("File", name)
		if file.is_private:
			continue

		old_url = file.file_url
		last_modified = file.attached_to_name and frappe.db.get_value(
			file.attached_to_doctype, file.attached_to_name, ["modified", "modified_by"], as_dict=True
		)
		renamed = None
		frappe.db.savepoint("make_file_private")
		try:
			if is_name_taken_in_private_folder(old_url):
				renamed = rename_public_file(old_url, file.attached_to_name)
				file.reload()
			make_private(file)
		except Exception as error:
			# Old data has many oddities; one file must not stop the migration. The disk is not part
			# of the transaction, and Frappe only moves a file back on a full rollback, so undo by hand.
			frappe.db.rollback(save_point="make_file_private")
			file.on_rollback()
			undo_rename(renamed)
			failed.append(f"{name} ({old_url}): {type(error).__name__}: {error}")
			continue

		if last_modified:
			# Frappe stamps the attached document when it changes the file URL.
			frappe.db.set_value(
				file.attached_to_doctype, file.attached_to_name, last_modified, update_modified=False
			)

		file.add_comment("Info", f"{COMMENT_PREFIX}{old_url} -> {file.file_url}")
		converted += 1

	if failed:
		frappe.log_error(title="make_beneficiary_documents_private", message="\n".join(failed))

	print(f"make_beneficiary_documents_private: {converted} converted, {len(failed)} failed.")


def make_private(file):
	old_url = file.file_url
	field = file.attached_to_field

	# Frappe writes the new URL into the attached field. That fails for a table field such as
	# additional_attachments, so Frappe must not see it. The table rows are updated below.
	is_table_field = bool(field) and not is_attach_field(file.attached_to_doctype, field)
	if is_table_field:
		file.attached_to_field = None

	file.is_private = 1
	file.save(ignore_permissions=True)

	if is_table_field:
		frappe.db.set_value("File", file.name, "attached_to_field", field, update_modified=False)
		repoint_attachment(file.attached_to_doctype, file.attached_to_name, field, old_url, file.file_url)


def is_attach_field(doctype, fieldname):
	df = frappe.get_meta(doctype).get_field(fieldname)
	return bool(df) and df.fieldtype in ATTACH_FIELDTYPES


def repoint_attachment(doctype, name, fieldname, old_url, new_url):
	"""Replace old_url by new_url in an Attach field, or in the Attach fields of a table's rows."""
	# A File can still point at a DocType that was deleted since.
	if not frappe.db.exists("DocType", doctype):
		return

	df = frappe.get_meta(doctype).get_field(fieldname)
	if not df:
		return

	if df.fieldtype in ATTACH_FIELDTYPES:
		if frappe.db.get_value(doctype, name, fieldname) == old_url:
			frappe.db.set_value(doctype, name, fieldname, new_url, update_modified=False)
	elif df.fieldtype == "Table":
		for column in frappe.get_meta(df.options).get("fields", {"fieldtype": ("in", ATTACH_FIELDTYPES)}):
			rows = frappe.get_all(
				df.options,
				filters={
					"parent": name,
					"parenttype": doctype,
					"parentfield": fieldname,
					column.fieldname: old_url,
				},
				pluck="name",
			)
			for row in rows:
				frappe.db.set_value(df.options, row, column.fieldname, new_url, update_modified=False)


def get_disk_path(file_url, folder):
	return frappe.get_site_path(folder, "files", file_url.rsplit("/", 1)[-1])


def is_name_taken_in_private_folder(file_url):
	return file_url.startswith("/files/") and os.path.exists(get_disk_path(file_url, "private"))


def rename_public_file(old_url, document_name):
	"""Add the document ID to the name of a public file, and repoint everything that used the old name.

	Returns (old path, new path) to undo the rename, or None when the file is missing on disk.
	"""
	source = get_disk_path(old_url, "public")
	if not os.path.exists(source):
		return None  # The conversion reports it.

	stem, extension = os.path.splitext(old_url.rsplit("/", 1)[-1])
	new_url = get_free_url(f"{stem} - {document_name}" if document_name else stem, extension)

	for file in frappe.get_all(
		"File",
		filters={"file_url": old_url, "is_private": 0},
		fields=["name", "attached_to_doctype", "attached_to_name", "attached_to_field"],
	):
		frappe.db.set_value("File", file.name, "file_url", new_url, update_modified=False)
		if file.attached_to_name and file.attached_to_field:
			# The document keeps its modified date.
			repoint_attachment(file.attached_to_doctype, file.attached_to_name, file.attached_to_field, old_url, new_url)

	target = get_disk_path(new_url, "public")
	os.rename(source, target)
	return source, target


def undo_rename(renamed):
	if renamed and os.path.exists(renamed[1]):
		os.rename(renamed[1], renamed[0])


def get_free_url(base, extension):
	"""The first of 'base.ext', 'base (2).ext', 'base (3).ext' that is free in both folders."""
	number = 1
	while True:
		name = f"{base}{extension}" if number == 1 else f"{base} ({number}){extension}"
		url = f"/files/{name}"
		if not any(os.path.exists(get_disk_path(url, folder)) for folder in ("public", "private")):
			return url
		number += 1
