import os

import frappe

DOCUMENT_DOCTYPES = ["Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document"]
# The report reads this comment to show what the patch changed.
COMMENT_PREFIX = "Made private by patch: "


def execute():
	"""Make the public documents of beneficiaries private.

	Saving a File with is_private set moves it on disk and updates its URL everywhere it is used.
	The attached document keeps its modified date, so list views keep their order.
	A public file whose name is already taken in the private folder gets the ID of its document added
	to the name first, for example 'scan - SA-1234-2024.png'.
	Each converted File gets a comment with its old and new URL. A file that cannot be moved
	(missing or already in the private folder) is reported and skipped, so one bad file does not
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
		if is_name_taken_in_private_folder(old_url):
			rename_public_file(old_url, file.attached_to_name)
			file.reload()
		attached_to = (file.attached_to_doctype, file.attached_to_name)
		last_modified = file.attached_to_name and frappe.db.get_value(
			*attached_to, ["modified", "modified_by"], as_dict=True
		)
		frappe.db.savepoint("make_file_private")
		try:
			file.is_private = 1
			file.save(ignore_permissions=True)
		except (FileNotFoundError, FileExistsError) as error:
			frappe.db.rollback(save_point="make_file_private")
			failed.append(f"{name} ({old_url}): {error}")
			continue

		if last_modified:
			# Frappe stamps the attached document when it changes the file URL.
			frappe.db.set_value(*attached_to, last_modified, update_modified=False)

		file.add_comment("Info", f"{COMMENT_PREFIX}{old_url} -> {file.file_url}")
		converted += 1

	if failed:
		frappe.log_error(title="make_beneficiary_documents_private", message="\n".join(failed))

	print(f"make_beneficiary_documents_private: {converted} converted, {len(failed)} failed.")


def get_disk_path(file_url, folder):
	return frappe.get_site_path(folder, "files", file_url.rsplit("/", 1)[-1])


def is_name_taken_in_private_folder(file_url):
	return file_url.startswith("/files/") and os.path.exists(get_disk_path(file_url, "private"))


def rename_public_file(old_url, document_name):
	"""Add the document ID to the name of a public file, and repoint everything that used the old name."""
	source = get_disk_path(old_url, "public")
	if not os.path.exists(source):
		return  # Missing on disk: the conversion reports it.

	stem, extension = os.path.splitext(old_url.rsplit("/", 1)[-1])
	new_url = get_free_url(f"{stem} - {document_name}" if document_name else stem, extension)
	os.rename(source, get_disk_path(new_url, "public"))

	for file in frappe.get_all(
		"File",
		filters={"file_url": old_url, "is_private": 0},
		fields=["name", "attached_to_doctype", "attached_to_name", "attached_to_field"],
	):
		frappe.db.set_value("File", file.name, "file_url", new_url, update_modified=False)
		if file.attached_to_name and file.attached_to_field:
			# Only the field that holds the old URL; the document keeps its modified date.
			target = (file.attached_to_doctype, file.attached_to_name)
			if frappe.db.get_value(*target, file.attached_to_field) == old_url:
				frappe.db.set_value(*target, file.attached_to_field, new_url, update_modified=False)


def get_free_url(base, extension):
	"""The first of 'base.ext', 'base (2).ext', 'base (3).ext' that is free in both folders."""
	number = 1
	while True:
		name = f"{base}{extension}" if number == 1 else f"{base} ({number}){extension}"
		url = f"/files/{name}"
		if not any(os.path.exists(get_disk_path(url, folder)) for folder in ("public", "private")):
			return url
		number += 1
