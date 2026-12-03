import os

import frappe
from frappe.tests import IntegrationTestCase

from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.patches.make_beneficiary_documents_private import COMMENT_PREFIX, execute


class TestMakeBeneficiaryDocumentsPrivate(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(make_beneficiary_user())
		self.registration = make_registration(0)
		frappe.set_user("Administrator")

	def make_public_file(self, name: str, doctype: str = "Beneficiaries Registration"):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": name,
				"content": f"content of {name}".encode(),
				"is_private": 0,
				"attached_to_doctype": doctype,
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)

	def test_public_documents_become_private(self):
		file = self.make_public_file("patch-test-document.txt")
		old_url = file.file_url
		self.assertTrue(old_url.startswith("/files/"))

		execute()

		file.reload()
		self.assertEqual(file.is_private, 1)
		self.assertTrue(file.file_url.startswith("/private/files/"))
		self.assertTrue(os.path.exists(frappe.get_site_path(file.file_url.lstrip("/"))))
		comment = frappe.db.get_value(
			"Comment",
			{"reference_doctype": "File", "reference_name": file.name, "comment_type": "Info"},
			"content",
		)
		self.assertEqual(comment, f"{COMMENT_PREFIX}{old_url} -> {file.file_url}")

	def test_the_attached_document_keeps_its_modified_date(self):
		last_modified = "2024-01-02 03:04:05.000000"
		frappe.db.set_value(
			"Beneficiaries Registration",
			self.registration,
			{"modified": last_modified, "modified_by": "Administrator"},
			update_modified=False,
		)
		self.make_public_file("patch-test-modified.txt")

		execute()

		values = frappe.db.get_value(
			"Beneficiaries Registration", self.registration, ["modified", "modified_by"], as_dict=True
		)
		self.assertEqual(str(values.modified), last_modified)

	def test_files_of_other_documents_stay_public(self):
		file = self.make_public_file("patch-test-image.txt", doctype="Donation Project")

		execute()

		file.reload()
		self.assertEqual(file.is_private, 0)

	def test_a_missing_file_does_not_stop_the_others(self):
		missing = self.make_public_file("patch-test-missing.txt")
		os.remove(frappe.get_site_path("public", "files", missing.file_url.split("/")[-1]))
		other = self.make_public_file("patch-test-other.txt")

		execute()

		other.reload()
		self.assertEqual(other.is_private, 1)
		missing.reload()
		self.assertEqual(missing.is_private, 0)
		self.assertFalse(frappe.db.exists("Comment", {"reference_doctype": "File", "reference_name": missing.name}))

	def test_running_twice_changes_nothing_more(self):
		file = self.make_public_file("patch-test-twice.txt")

		execute()
		file.reload()
		url = file.file_url
		execute()

		file.reload()
		self.assertEqual(file.file_url, url)
