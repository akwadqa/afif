import os

import frappe
from frappe.tests import IntegrationTestCase

from afif.afif.report.beneficiary_document_privacy.beneficiary_document_privacy import execute
from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.patches.make_beneficiary_documents_private import execute as make_documents_private
from afif.tests.test_make_beneficiary_documents_private import limit_patch_to_test_files, remove_test_files


class TestBeneficiaryDocumentPrivacyReport(IntegrationTestCase):
	def setUp(self):
		limit_patch_to_test_files(self)
		remove_test_files("report-test-")
		self.addCleanup(remove_test_files, "report-test-")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(make_beneficiary_user())
		self.registration = make_registration(0)
		frappe.set_user("Administrator")

	def make_file(self, name: str, is_private: int):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": name,
				"content": f"content of {name}".encode(),
				"is_private": is_private,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)

	def get_row(self, file, **filters):
		rows = execute(filters)[1]
		return next((row for row in rows if row.name == file.name), None)

	def test_a_public_file_is_reported_as_still_public(self):
		file = self.make_file("report-test-public.txt", is_private=0)

		row = self.get_row(file)

		self.assertEqual((row.result, row.disk), ("Still public", "Found"))
		status = frappe.db.get_value("Beneficiaries Registration", self.registration, "workflow_state")
		self.assertEqual(row.registration_status, status)

	def test_a_file_converted_by_the_patch_shows_its_old_url(self):
		file = self.make_file("patch-test-report-converted.txt", is_private=0)
		old_url = file.file_url

		make_documents_private()
		file.reload()
		row = self.get_row(file)

		self.assertEqual(row.result, "Converted by patch")
		self.assertEqual((row.old_url, row.file_url), (old_url, file.file_url))

	def test_a_file_that_was_private_from_the_start_is_not_counted_as_converted(self):
		file = self.make_file("report-test-private.txt", is_private=1)

		self.assertEqual(self.get_row(file).result, "Private (not by patch)")

	def test_a_missing_file_is_reported(self):
		file = self.make_file("report-test-missing.txt", is_private=0)
		os.remove(frappe.get_site_path("public", "files", file.file_url.split("/")[-1]))

		self.assertEqual(self.get_row(file).disk, "Missing")

	def test_the_result_filter_keeps_only_that_result(self):
		public = self.make_file("report-test-filter-public.txt", is_private=0)
		private = self.make_file("report-test-filter-private.txt", is_private=1)

		self.assertIsNotNone(self.get_row(public, result="Still public"))
		self.assertIsNone(self.get_row(private, result="Still public"))

	def test_other_document_types_are_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			execute({"attached_to_doctype": "Donation Project"})
