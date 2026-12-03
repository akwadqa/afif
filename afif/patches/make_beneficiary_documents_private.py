import frappe

DOCUMENT_DOCTYPES = ["Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document"]


def execute():
	"""Make the public documents of beneficiaries private.

	Saving a File with is_private set moves it on disk and updates its URL everywhere it is used.
	A file that cannot be moved (missing or already in the private folder) is reported and skipped,
	so one bad file does not stop the migration. Run again after fixing it.
	"""
	failed = []

	for name in frappe.get_all(
		"File", filters={"is_private": 0, "attached_to_doctype": ["in", DOCUMENT_DOCTYPES]}, pluck="name"
	):
		# An earlier File that shares the same file_url may have converted this one already.
		file = frappe.get_doc("File", name)
		if file.is_private:
			continue

		frappe.db.savepoint("make_file_private")
		try:
			file.is_private = 1
			file.save(ignore_permissions=True)
		except (FileNotFoundError, FileExistsError) as error:
			frappe.db.rollback(save_point="make_file_private")
			failed.append(f"{name} ({file.file_url}): {error}")

	if failed:
		frappe.log_error(title="make_beneficiary_documents_private", message="\n".join(failed))
		print(f"{len(failed)} file(s) could not be made private. See the Error Log.")
