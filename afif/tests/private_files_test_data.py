"""Test data for the patch make_beneficiary_documents_private.

Run on a test or staging site, in this order:

	bench --site <site> execute afif.tests.private_files_test_data.create
	bench --site <site> execute afif.patches.make_beneficiary_documents_private.execute
	bench --site <site> execute afif.tests.private_files_test_data.check
	bench --site <site> execute afif.tests.private_files_test_data.clean

The patch converts every public beneficiary file on the site, not only this test data.
Check how many there are before you run it.
"""

import os
import random

import frappe
from frappe.utils import get_datetime

NAME_MARKER = "PRIVACY PATCH TEST"
FILE_PREFIX = "privacy-patch-test-"
OLD_MODIFIED = "2020-01-01 00:00:00.000000"
STATE_KEY = "privacy_patch_test_state"


def create():
	"""Make one registration with three public files: one in a field, one without a field, one missing on disk."""
	registration = frappe.get_doc(
		{
			"doctype": "Beneficiaries Registration",
			"is_scholarship": 0,
			"en_name": NAME_MARKER,
			"ar_name": "اختبار الملفات",
			"email": "privacy-patch-test@example.com",
			"ben_primary_idtype": "Qatari Id",
			"ben_primary_idnumber": str(random.randint(10**10, 10**11 - 1)),
			"passport_number": "A1234567",
			"marital_status": "Separated",
			"currently_working": "Yes",
			"documents_confirmation": 1,
			"verification_consent": 1,
			"cancellation_right": 1,
			"current_step": 5,
		}
	).insert(ignore_permissions=True)

	in_field = make_public_file(registration.name, "in-field.txt")
	frappe.db.set_value("Beneficiaries Registration", registration.name, "qid", in_field.file_url)
	frappe.db.set_value("File", in_field.name, "attached_to_field", "qid")

	make_public_file(registration.name, "no-field.txt")

	missing = make_public_file(registration.name, "missing.txt")
	os.remove(get_disk_path(missing.file_url, is_private=0))

	# An old date shows that the patch does not move the registration to the top of the list.
	frappe.db.set_value(
		"Beneficiaries Registration", registration.name, "modified", OLD_MODIFIED, update_modified=False
	)
	state = frappe.db.get_value("Beneficiaries Registration", registration.name, ["workflow_state", "status"], as_dict=True)
	frappe.cache.set_value(STATE_KEY, {"registration": registration.name, **state})

	print(f"Created registration {registration.name} with 3 public files.")
	print(f"State: {state.workflow_state} / {state.status}. Modified: {OLD_MODIFIED}.")


def check():
	"""Print PASS or FAIL for what the patch should have done to the test data."""
	saved = frappe.cache.get_value(STATE_KEY)
	if not saved:
		frappe.throw("No test data found. Run create first.")

	registration = frappe.get_doc("Beneficiaries Registration", saved["registration"])
	files = {file.file_name: file for file in get_files(registration.name)}
	in_field = files[f"{FILE_PREFIX}in-field.txt"]
	no_field = files[f"{FILE_PREFIX}no-field.txt"]
	missing = files[f"{FILE_PREFIX}missing.txt"]

	results = {
		"file in a field is private": in_field.is_private == 1,
		"its URL is /private/files/": in_field.file_url.startswith("/private/files/"),
		"it is on disk in the private folder": os.path.exists(get_disk_path(in_field.file_url, is_private=1)),
		"the registration field has the new URL": registration.qid == in_field.file_url,
		"file without a field is private": no_field.is_private == 1,
		"missing file stays public": missing.is_private == 0 and missing.file_url.startswith("/files/"),
		"status is unchanged": (registration.workflow_state, registration.status)
		== (saved["workflow_state"], saved["status"]),
		"modified date is unchanged": registration.modified == get_datetime(OLD_MODIFIED),
		"converted files have a comment": all(has_patch_comment(file.name) for file in (in_field, no_field)),
		"missing file has no comment": not has_patch_comment(missing.name),
	}

	for check_name, passed in results.items():
		print(("PASS  " if passed else "FAIL  ") + check_name)
	print("The missing file should also be listed in the Error Log (make_beneficiary_documents_private).")


def clean():
	"""Delete the test registration and its files."""
	saved = frappe.cache.get_value(STATE_KEY)
	names = {saved["registration"]} if saved else set()
	names.update(frappe.get_all("Beneficiaries Registration", filters={"en_name": NAME_MARKER}, pluck="name"))

	for name in names:
		for file in get_files(name):
			frappe.delete_doc("File", file.name, force=True, ignore_permissions=True)
		frappe.delete_doc("Beneficiaries Registration", name, force=True, ignore_permissions=True)

	frappe.cache.delete_value(STATE_KEY)
	print(f"Deleted {len(names)} test registration(s).")


def make_public_file(registration: str, name: str):
	return frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{FILE_PREFIX}{name}",
			"content": f"test content {name}".encode(),
			"is_private": 0,
			"attached_to_doctype": "Beneficiaries Registration",
			"attached_to_name": registration,
		}
	).insert(ignore_permissions=True)


def get_files(registration: str):
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Beneficiaries Registration", "attached_to_name": registration},
		fields=["name", "file_name", "file_url", "is_private"],
	)


def get_disk_path(file_url: str, is_private: int) -> str:
	return frappe.get_site_path("private" if is_private else "public", "files", file_url.rsplit("/", 1)[-1])


def has_patch_comment(file_name: str) -> bool:
	return bool(
		frappe.db.exists(
			"Comment",
			{"reference_doctype": "File", "reference_name": file_name, "comment_type": "Info"},
		)
	)
