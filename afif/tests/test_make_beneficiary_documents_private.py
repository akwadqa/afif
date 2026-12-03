import csv
import os
import shutil
import tempfile
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime

from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.patches.make_beneficiary_documents_private import COMMENT_ARROW, COMMENT_PREFIX, execute

OLD_MODIFIED = "2024-01-02 03:04:05"


class TestMakeBeneficiaryDocumentsPrivate(IntegrationTestCase):
	def setUp(self):
		limit_patch_to_test_files(self)
		self.addCleanup(frappe.set_user, "Administrator")

		frappe.set_user(make_beneficiary_user())
		self.registration = make_registration(0)
		frappe.set_user("Administrator")
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, "modified", OLD_MODIFIED, update_modified=False
		)

	def make_file(self, file_name, content=None, is_private=0, doctype="Beneficiaries Registration", name=None):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"content": content or f"content of {file_name}".encode(),
				"is_private": is_private,
				"attached_to_doctype": doctype,
				"attached_to_name": name or self.registration,
			}
		).insert(ignore_permissions=True)

	def put_in_field(self, file, fieldname, registration=None):
		frappe.db.set_value("File", file.name, "attached_to_field", fieldname)
		frappe.db.set_value(
			"Beneficiaries Registration", registration or self.registration, fieldname, file.file_url, update_modified=False
		)

	def get_field(self, fieldname, registration=None):
		return frappe.db.get_value("Beneficiaries Registration", registration or self.registration, fieldname)

	def read(self, file_url):
		with open(frappe.get_site_path(file_url.lstrip("/")), "rb") as handle:
			return handle.read()

	def test_a_document_file_is_moved_and_its_field_updated(self):
		file = self.make_file("patch-test-qid.txt")
		self.put_in_field(file, "qid")
		old_url = file.file_url

		execute()

		file.reload()
		self.assertEqual((file.is_private, file.file_url), (1, "/private/files/patch-test-qid.txt"))
		self.assertEqual(self.get_field("qid"), file.file_url)
		self.assertEqual(self.read(file.file_url), b"content of patch-test-qid.txt")
		self.assertFalse(os.path.exists(frappe.get_site_path("public", "files", "patch-test-qid.txt")))
		comment = frappe.db.get_value("Comment", {"reference_doctype": "File", "reference_name": file.name}, "content")
		self.assertEqual(comment, f"{COMMENT_PREFIX}{old_url}{COMMENT_ARROW}{file.file_url}")

	def test_the_document_keeps_its_modified_date(self):
		self.put_in_field(self.make_file("patch-test-modified.txt"), "passport")

		execute()

		modified = frappe.db.get_value("Beneficiaries Registration", self.registration, "modified")
		self.assertEqual(modified, get_datetime(OLD_MODIFIED))

	def test_every_field_and_record_that_shares_the_url_is_updated(self):
		file = self.make_file("patch-test-shared.txt")
		self.put_in_field(file, "qid")
		second = frappe.get_doc(
			{
				"doctype": "File",
				"file_url": file.file_url,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)
		self.put_in_field(second, "passport")

		execute()

		file.reload()
		second.reload()
		self.assertEqual(second.file_url, file.file_url)
		self.assertEqual((self.get_field("qid"), self.get_field("passport")), (file.file_url, file.file_url))

	def test_a_field_without_its_own_file_record_is_updated(self):
		file = self.make_file("patch-test-orphan.txt")
		frappe.db.set_value("Beneficiaries Registration", self.registration, "iban_picture", file.file_url)

		execute()

		file.reload()
		self.assertEqual(self.get_field("iban_picture"), file.file_url)

	def test_a_field_that_holds_another_file_is_not_touched(self):
		old = self.make_file("patch-test-replaced.txt")
		frappe.db.set_value("File", old.name, "attached_to_field", "qid")
		current = self.make_file("patch-test-current.txt", is_private=1)
		frappe.db.set_value("Beneficiaries Registration", self.registration, "qid", current.file_url)

		execute()

		self.assertEqual(self.get_field("qid"), current.file_url)

	def test_a_name_taken_in_the_private_folder_gets_the_document_id(self):
		taken = self.make_file("patch-test-taken.txt", content=b"private copy", is_private=1)
		public = self.make_file("patch-test-taken.txt", content=b"public copy")
		self.put_in_field(public, "qid")

		execute()

		public.reload()
		self.assertEqual(public.file_url, f"/private/files/patch-test-taken - {self.registration}.txt")
		self.assertEqual(self.read(public.file_url), b"public copy")
		self.assertEqual(self.read(taken.file_url), b"private copy")

	def test_a_file_another_record_still_uses_is_copied(self):
		document = self.make_file("patch-test-shared-other.txt")
		# Not a beneficiary document, for example a donation image that has the same file.
		other = frappe.get_doc({"doctype": "File", "file_url": document.file_url}).insert(ignore_permissions=True)

		execute()

		document.reload()
		other.reload()
		self.assertEqual(document.is_private, 1)
		self.assertEqual((other.is_private, other.file_url), (0, "/files/patch-test-shared-other.txt"))
		self.assertTrue(os.path.exists(frappe.get_site_path("public", "files", "patch-test-shared-other.txt")))
		self.assertTrue(os.path.exists(frappe.get_site_path(document.file_url.lstrip("/"))))

	def test_a_public_thumbnail_is_moved_with_its_file(self):
		file = self.make_file("patch-test-image.txt")
		thumbnail = frappe.get_site_path("public", "files", "patch-test-image_small.txt")
		with open(thumbnail, "wb") as handle:
			handle.write(b"thumbnail")
		frappe.db.set_value("File", file.name, "thumbnail_url", "/files/patch-test-image_small.txt")

		execute()

		file.reload()
		self.assertEqual(file.thumbnail_url, "/private/files/patch-test-image_small.txt")
		self.assertFalse(os.path.exists(thumbnail))

	def test_a_missing_file_changes_nothing_and_the_others_continue(self):
		missing = self.make_file("patch-test-missing.txt")
		self.put_in_field(missing, "qid")
		os.remove(frappe.get_site_path("public", "files", "patch-test-missing.txt"))
		other = self.make_file("patch-test-other.txt")

		execute()

		missing.reload()
		other.reload()
		self.assertEqual((missing.is_private, missing.file_url), (0, "/files/patch-test-missing.txt"))
		self.assertEqual(self.get_field("qid"), "/files/patch-test-missing.txt")
		self.assertEqual(other.is_private, 1)

	def test_a_failure_while_moving_puts_everything_back(self):
		file = self.make_file("patch-test-failing.txt")
		self.put_in_field(file, "qid")

		with patch("afif.patches.make_beneficiary_documents_private.shutil.move", side_effect=OSError("disk full")):
			execute()

		file.reload()
		self.assertEqual((file.is_private, file.file_url), (0, "/files/patch-test-failing.txt"))
		self.assertEqual(self.get_field("qid"), "/files/patch-test-failing.txt")
		self.assertTrue(os.path.exists(frappe.get_site_path("public", "files", "patch-test-failing.txt")))
		self.assertFalse(frappe.db.exists("Comment", {"reference_doctype": "File", "reference_name": file.name}))

	def test_a_failing_thumbnail_undoes_the_file_move(self):
		file = self.make_file("patch-test-undo.txt")
		with open(frappe.get_site_path("public", "files", "patch-test-undo_small.txt"), "wb") as handle:
			handle.write(b"thumbnail")
		frappe.db.set_value("File", file.name, "thumbnail_url", "/files/patch-test-undo_small.txt")
		move = shutil.move

		def fail_on_thumbnail(source, target):
			if "_small" in source:
				raise OSError("disk full")
			return move(source, target)

		with patch("afif.patches.make_beneficiary_documents_private.shutil.move", side_effect=fail_on_thumbnail):
			execute()

		self.assertTrue(os.path.exists(frappe.get_site_path("public", "files", "patch-test-undo.txt")))
		self.assertFalse(os.path.exists(frappe.get_site_path("private", "files", "patch-test-undo.txt")))
		file.reload()
		self.assertEqual(file.is_private, 0)

	def test_running_twice_changes_nothing_more(self):
		file = self.make_file("patch-test-twice.txt")

		execute()
		file.reload()
		url = file.file_url
		execute()

		file.reload()
		self.assertEqual(file.file_url, url)
		self.assertEqual(frappe.db.count("Comment", {"reference_doctype": "File", "reference_name": file.name}), 1)

	def test_a_dry_run_changes_nothing_and_logs_what_it_would_change(self):
		file = self.make_file("patch-test-dry.txt")
		self.put_in_field(file, "qid")

		rows = read_log(execute(dry_run=True))

		file.reload()
		self.assertEqual((file.is_private, file.file_url), (0, "/files/patch-test-dry.txt"))
		self.assertEqual(self.get_field("qid"), "/files/patch-test-dry.txt")
		self.assertTrue(os.path.exists(frappe.get_site_path("public", "files", "patch-test-dry.txt")))
		self.assertFalse(frappe.db.exists("Comment", {"reference_doctype": "File", "reference_name": file.name}))
		self.assertIn(
			("would change", "Beneficiaries Registration", self.registration, "qid", "/files/patch-test-dry.txt", "/private/files/patch-test-dry.txt"),
			rows,
		)

	def test_the_log_lists_every_change(self):
		file = self.make_file("patch-test-log.txt")
		self.put_in_field(file, "qid")
		old, new = "/files/patch-test-log.txt", "/private/files/patch-test-log.txt"

		rows = read_log(execute())

		self.assertIn(("changed", "File", file.name, "file_url", old, new), rows)
		self.assertIn(("changed", "Beneficiaries Registration", self.registration, "qid", old, new), rows)
		self.assertIn(("changed", "Disk", "move", "", old, new), rows)

	def test_the_log_lists_a_failure_with_its_reason(self):
		file = self.make_file("patch-test-log-missing.txt")
		os.remove(frappe.get_site_path("public", "files", "patch-test-log-missing.txt"))

		with open(execute(), encoding="utf-8-sig") as handle:
			failures = [row for row in csv.DictReader(handle) if row["result"] == "failed"]

		failure = next(row for row in failures if row["old_value"] == file.file_url)
		self.assertTrue(failure["error"].startswith("FileNotFoundError"))


def read_log(path):
	"""The log rows without the error column, for easy comparison."""
	with open(path, encoding="utf-8-sig") as handle:
		return [tuple(row[:6]) for row in list(csv.reader(handle))[1:]]


def remove_test_files(*prefixes):
	"""Database changes roll back after each test but files on disk stay, so remove them by name."""
	for folder in ("public", "private"):
		directory = frappe.get_site_path(folder, "files")
		for name in os.listdir(directory):
			if name.startswith(prefixes):
				os.remove(os.path.join(directory, name))


def limit_patch_to_test_files(test_case):
	"""Make the patch see only files named patch-test-*, so the tests never touch real files on the site.

	Also starts and ends each test with no patch-test-* files on disk.
	"""
	remove_test_files("patch-test-")
	test_case.addCleanup(remove_test_files, "patch-test-")
	log_folder = tempfile.mkdtemp()
	test_case.addCleanup(shutil.rmtree, log_folder, True)
	module = "afif.patches.make_beneficiary_documents_private"
	get_file_urls = frappe.get_attr(f"{module}.get_file_urls")
	get_field_references = frappe.get_attr(f"{module}.get_field_references")

	def is_test_url(url):
		return "patch-test-" in url

	for patcher in (
		patch(f"{module}.get_file_urls", lambda: {url for url in get_file_urls() if is_test_url(url)}),
		patch(
			f"{module}.get_field_references",
			lambda: {url: refs for url, refs in get_field_references().items() if is_test_url(url)},
		),
		# The patch commits after each file; the test must stay inside its own transaction.
		patch("frappe.db.commit"),
		patch(f"{module}.get_log_folder", lambda: log_folder),
	):
		patcher.start()
		test_case.addCleanup(patcher.stop)
