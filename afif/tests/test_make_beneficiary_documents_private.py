import os
from unittest.mock import patch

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

	def make_public_file(self, name: str, doctype: str = "Beneficiaries Registration", content: bytes | None = None):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": name,
				"content": content or f"content of {name}".encode(),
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

	def test_a_name_already_used_in_the_private_folder_is_not_overwritten(self):
		private = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "patch-test-collision.txt",
				"content": b"private copy",
				"is_private": 1,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)
		public = self.make_public_file("patch-test-collision.txt", content=b"public copy")
		frappe.db.set_value("File", public.name, "attached_to_field", "qid")
		frappe.db.set_value("Beneficiaries Registration", self.registration, "qid", public.file_url)

		execute()

		public.reload()
		self.assertEqual(public.is_private, 1)
		self.assertEqual(public.file_url, f"/private/files/patch-test-collision - {self.registration}.txt")
		self.assertEqual(frappe.db.get_value("Beneficiaries Registration", self.registration, "qid"), public.file_url)
		with open(frappe.get_site_path(private.file_url.lstrip("/")), "rb") as handle:
			self.assertEqual(handle.read(), b"private copy")
		with open(frappe.get_site_path(public.file_url.lstrip("/")), "rb") as handle:
			self.assertEqual(handle.read(), b"public copy")

	def test_a_file_in_a_table_field_is_converted_and_its_row_is_updated(self):
		private = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "patch-test-table.txt",
				"content": b"private copy",
				"is_private": 1,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)
		public = self.make_public_file("patch-test-table.txt", content=b"public copy")
		frappe.db.set_value("File", public.name, "attached_to_field", "additional_attachments")
		row = frappe.get_doc(
			{
				"doctype": "Beneficiary Additional Document",
				"parent": self.registration,
				"parenttype": "Beneficiaries Registration",
				"parentfield": "additional_attachments",
				"attachment": public.file_url,
			}
		).insert(ignore_permissions=True)

		execute()

		public.reload()
		self.assertEqual(public.is_private, 1)
		self.assertEqual(public.attached_to_field, "additional_attachments")
		self.assertEqual(public.file_url, f"/private/files/patch-test-table - {self.registration}.txt")
		self.assertEqual(frappe.db.get_value("Beneficiary Additional Document", row.name, "attachment"), public.file_url)
		self.assertTrue(os.path.exists(frappe.get_site_path(private.file_url.lstrip("/"))))

	def test_a_failing_file_is_put_back_and_the_others_still_convert(self):
		failing = self.make_public_file("patch-test-failing.txt")
		other = self.make_public_file("patch-test-ok.txt")
		save = frappe.model.document.Document.save

		def fail_after_the_move(doc, *args, **kwargs):
			result = save(doc, *args, **kwargs)
			if doc.doctype == "File" and doc.name == failing.name:
				raise frappe.ValidationError("failure after the move")
			return result

		with patch("frappe.model.document.Document.save", fail_after_the_move):
			execute()

		failing.reload()
		self.assertEqual((failing.is_private, failing.file_url), (0, "/files/patch-test-failing.txt"))
		self.assertTrue(os.path.exists(frappe.get_site_path("public", "files", "patch-test-failing.txt")))
		other.reload()
		self.assertEqual(other.is_private, 1)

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
