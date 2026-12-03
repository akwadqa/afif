import frappe

DOCUMENT_DOCTYPES = ["Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document"]
# The report reads this comment to show what the patch changed.
COMMENT_PREFIX = "Made private by patch: "


def execute():
	"""Make the public documents of beneficiaries private.

	Saving a File with is_private set moves it on disk and updates its URL everywhere it is used.
	The attached document keeps its modified date, so list views keep their order.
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
