import os

import frappe
from frappe.tests import IntegrationTestCase

from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.hooks_call import clear_attachments_and_update_status


class TestClearBeneficiaryAttachments(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")

		frappe.set_user(make_beneficiary_user())
		self.registration = make_registration(0)
		frappe.set_user("Administrator")

	def make_file(self, file_name, doctype="Beneficiaries Registration", content=None):
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"content": content or f"content of {file_name}".encode(),
				"is_private": 1,
				"attached_to_doctype": doctype,
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)
		self.addCleanup(self.remove_from_disk, file)
		return file

	def remove_from_disk(self, file):
		if os.path.exists(self.path_of(file)):
			os.remove(self.path_of(file))

	def path_of(self, file):
		return frappe.get_site_path(file.file_url.lstrip("/"))

	def test_attachments_are_removed_from_the_database_and_from_disk(self):
		file = self.make_file("clear-test-qid.txt")
		path = self.path_of(file)
		self.assertTrue(os.path.exists(path))

		clear_attachments_and_update_status(self.registration)

		self.assertFalse(frappe.db.exists("File", file.name))
		self.assertFalse(os.path.exists(path))

	def test_files_attached_to_another_doctype_with_the_same_name_are_kept(self):
		other = self.make_file("clear-test-other.txt", doctype="Beneficiary Request")

		clear_attachments_and_update_status(self.registration)

		self.assertTrue(frappe.db.exists("File", other.name))
		self.assertTrue(os.path.exists(self.path_of(other)))

	def test_a_file_shared_with_another_record_stays_on_disk(self):
		content = b"content shared by two files"
		own = self.make_file("clear-test-shared.txt", content=content)
		other = self.make_file("clear-test-shared.txt", doctype="Beneficiary Request", content=content)
		self.assertEqual(own.file_url, other.file_url)

		clear_attachments_and_update_status(self.registration)

		self.assertFalse(frappe.db.exists("File", own.name))
		self.assertTrue(frappe.db.exists("File", other.name))
		self.assertTrue(os.path.exists(self.path_of(other)))

	def test_a_file_already_missing_from_disk_is_still_removed(self):
		file = self.make_file("clear-test-missing.txt")
		os.remove(self.path_of(file))

		clear_attachments_and_update_status(self.registration)

		self.assertFalse(frappe.db.exists("File", file.name))

	def test_registration_is_marked_as_update_required(self):
		clear_attachments_and_update_status(self.registration)

		registration = frappe.db.get_value(
			"Beneficiaries Registration",
			self.registration,
			["status", "workflow_state", "update_required"],
			as_dict=True,
		)
		self.assertEqual(
			(registration.status, registration.workflow_state, registration.update_required),
			("Update Required", "Update Required", 1),
		)
