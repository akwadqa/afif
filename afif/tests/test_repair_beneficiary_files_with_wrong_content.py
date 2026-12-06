import csv
import hashlib
import os
import shutil
import tempfile
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime

from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.patches.make_beneficiary_documents_private import COMMENT_ARROW, COMMENT_PREFIX
from afif.patches.repair_beneficiary_files_with_wrong_content import REPAIR_COMMENT_PREFIX, Repair, execute
from afif.tests.test_make_beneficiary_documents_private import remove_test_files

MODULE = "afif.patches.repair_beneficiary_files_with_wrong_content"
OLD_MODIFIED = "2024-01-02 03:04:05"
OWN_CONTENT = b"own document"
OTHER_CONTENT = b"other beneficiary"


class TestRepairBeneficiaryFilesWithWrongContent(IntegrationTestCase):
	def setUp(self):
		limit_repair_to_test_files(self)
		self.addCleanup(frappe.set_user, "Administrator")

		frappe.set_user(make_beneficiary_user())
		self.registration = make_registration(0)
		frappe.set_user(make_beneficiary_user())
		self.other_registration = make_registration(0)
		frappe.set_user("Administrator")
		for registration in (self.registration, self.other_registration):
			frappe.db.set_value(
				"Beneficiaries Registration", registration, "modified", OLD_MODIFIED, update_modified=False
			)

	def make_file(self, file_name, content, is_private=1, name=None):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"content": content,
				"is_private": is_private,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": name or self.registration,
			}
		).insert(ignore_permissions=True)

	def make_misdirected_file(self, fieldname="qid"):
		"""The state the privacy patch left: this registration's File points to the other registration's upload.

		The other upload's URL differs only in case, so the patch's database lookup took both.
		"""
		other = self.make_file("patch-test-Report.txt", OTHER_CONTENT, name=self.other_registration)
		own = self.make_file("patch-test-report.txt", OWN_CONTENT, is_private=0)
		frappe.db.set_value(
			"File",
			own.name,
			{"file_url": other.file_url, "is_private": 1, "attached_to_field": fieldname},
			update_modified=False,
		)
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, fieldname, other.file_url, update_modified=False
		)
		add_comment(own.name, f"{COMMENT_PREFIX}/files/patch-test-Report.txt{COMMENT_ARROW}{other.file_url}")
		own.reload()
		return own, other

	def make_record_of(self, file_url, content, fieldname=None):
		"""Another File of this registration for an existing file_url, holding the given content."""
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_url": file_url,
				"attached_to_doctype": "Beneficiaries Registration",
				"attached_to_name": self.registration,
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value(
			"File",
			file.name,
			{
				"content_hash": hashlib.md5(content).hexdigest(),
				"file_size": len(content),
				"file_name": "patch-test-report.txt",
				"attached_to_field": fieldname,
			},
			update_modified=False,
		)
		file.reload()
		return file

	def get_field(self, fieldname):
		return frappe.db.get_value("Beneficiaries Registration", self.registration, fieldname)

	def expected_url(self):
		return f"/private/files/patch-test-report - {self.registration}.txt"

	def test_a_file_that_shows_another_upload_gets_a_copy_of_its_own_content(self):
		own, other = self.make_misdirected_file()

		execute(file_names=[own.name])

		own.reload()
		self.assertEqual((own.file_url, own.is_private), (self.expected_url(), 1))
		self.assertEqual(read(own.file_url), OWN_CONTENT)
		self.assertEqual(read(other.file_url), OTHER_CONTENT)
		other.reload()
		self.assertEqual(other.file_url, "/private/files/patch-test-Report.txt")
		comment = frappe.db.get_value(
			"Comment",
			{
				"reference_doctype": "File",
				"reference_name": own.name,
				"content": ["like", f"{REPAIR_COMMENT_PREFIX}%"],
			},
			"content",
		)
		self.assertEqual(comment, f"{REPAIR_COMMENT_PREFIX}{other.file_url}{COMMENT_ARROW}{own.file_url}")

	def test_every_existing_file_is_kept(self):
		own, other = self.make_misdirected_file()

		execute(file_names=[own.name])

		self.assertEqual(read("/files/patch-test-report.txt"), OWN_CONTENT)
		self.assertEqual(read(other.file_url), OTHER_CONTENT)

	def test_the_field_that_showed_the_wrong_file_is_updated(self):
		own, _other = self.make_misdirected_file()

		execute(file_names=[own.name])

		own.reload()
		self.assertEqual(self.get_field("qid"), own.file_url)

	def test_the_document_and_the_file_keep_their_modified_date(self):
		own, _other = self.make_misdirected_file()
		file_modified = frappe.db.get_value("File", own.name, "modified")

		execute(file_names=[own.name])

		self.assertEqual(
			frappe.db.get_value("Beneficiaries Registration", self.registration, "modified"),
			get_datetime(OLD_MODIFIED),
		)
		self.assertEqual(frappe.db.get_value("File", own.name, "modified"), file_modified)

	def test_a_field_that_shows_a_file_its_document_owns_is_left(self):
		own, other = self.make_misdirected_file()
		self.make_record_of(other.file_url, OTHER_CONTENT)

		rows = read_log(execute(file_names=[own.name]))

		own.reload()
		self.assertEqual(own.file_url, self.expected_url())
		self.assertEqual(self.get_field("qid"), other.file_url)
		self.assertIn(
			("field left", "Beneficiaries Registration", self.registration, "qid"),
			[row_key(row) for row in rows],
		)

	def test_a_file_that_holds_its_own_content_is_left_alone(self):
		file = self.make_file("patch-test-correct.txt", b"correct")

		rows = read_log(execute(file_names=[file.name]))

		file.reload()
		self.assertEqual(file.file_url, "/private/files/patch-test-correct.txt")
		self.assertIn(("correct", file.name), [(row["result"], row["file"]) for row in rows])

	def test_a_file_whose_content_is_nowhere_on_disk_is_skipped(self):
		own, other = self.make_misdirected_file()
		os.remove(frappe.get_site_path("public", "files", "patch-test-report.txt"))

		rows = read_log(execute(file_names=[own.name]))

		own.reload()
		self.assertEqual(own.file_url, other.file_url)
		self.assertEqual(self.get_field("qid"), other.file_url)
		self.assertIn(("skipped", own.name), [(row["result"], row["file"]) for row in rows])

	def test_files_of_one_document_with_the_same_content_share_one_copy(self):
		own, other = self.make_misdirected_file()
		second = self.make_record_of(other.file_url, OWN_CONTENT, fieldname="passport")
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, "passport", other.file_url, update_modified=False
		)

		execute(file_names=[own.name, second.name])

		own.reload()
		second.reload()
		self.assertEqual((own.file_url, second.file_url), (self.expected_url(), self.expected_url()))
		self.assertEqual(
			(self.get_field("qid"), self.get_field("passport")), (self.expected_url(), self.expected_url())
		)

	def put_own_content_in_field(self, fieldname="qid"):
		"""The field shows a private copy of the File's own content, as the privacy patch left many fields."""
		url = "/private/files/patch-test-field-copy.txt"
		with open(frappe.get_site_path(url.lstrip("/")), "wb") as handle:
			handle.write(OWN_CONTENT)
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, fieldname, url, update_modified=False
		)
		return url

	def test_a_file_whose_field_already_shows_its_content_gets_the_field_url(self):
		own, _other = self.make_misdirected_file()
		field_url = self.put_own_content_in_field()

		rows = read_log(execute(file_names=[own.name]))

		own.reload()
		self.assertEqual((own.file_url, own.is_private), (field_url, 1))
		self.assertEqual(self.get_field("qid"), field_url)
		self.assertFalse(os.path.exists(frappe.get_site_path(self.expected_url().lstrip("/"))))
		self.assertNotIn("Disk", [row["doctype"] for row in rows])
		self.assertIn(
			("field left", "Beneficiaries Registration", self.registration, "qid"),
			[row_key(row) for row in rows],
		)

	def test_a_field_with_other_content_is_not_reused(self):
		own, _other = self.make_misdirected_file()
		url = "/private/files/patch-test-field-other.txt"
		with open(frappe.get_site_path(url.lstrip("/")), "wb") as handle:
			handle.write(b"something else")
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, "qid", url, update_modified=False
		)

		execute(file_names=[own.name])

		own.reload()
		self.assertEqual(own.file_url, self.expected_url())
		self.assertEqual(self.get_field("qid"), url)

	def test_the_other_files_of_the_document_share_the_copy_a_field_already_shows(self):
		own, other = self.make_misdirected_file()
		field_url = self.put_own_content_in_field()
		second = self.make_record_of(other.file_url, OWN_CONTENT, fieldname="passport")
		frappe.db.set_value(
			"Beneficiaries Registration", self.registration, "passport", other.file_url, update_modified=False
		)

		execute(file_names=[own.name, second.name])

		own.reload()
		second.reload()
		self.assertEqual((own.file_url, second.file_url), (field_url, field_url))
		self.assertEqual((self.get_field("qid"), self.get_field("passport")), (field_url, field_url))
		self.assertFalse(os.path.exists(frappe.get_site_path(self.expected_url().lstrip("/"))))

	def test_the_new_name_avoids_a_name_taken_in_another_spelling(self):
		own, _other = self.make_misdirected_file()
		with open(
			frappe.get_site_path("private", "files", f"PATCH-TEST-REPORT - {self.registration}.txt"), "wb"
		) as handle:
			handle.write(b"taken")

		execute(file_names=[own.name])

		own.reload()
		self.assertEqual(own.file_url, f"/private/files/patch-test-report - {self.registration} (2).txt")
		self.assertEqual(read(own.file_url), OWN_CONTENT)

	def test_a_dry_run_changes_nothing_and_logs_what_it_would_change(self):
		own, other = self.make_misdirected_file()

		rows = read_log(execute(dry_run=True, file_names=[own.name]))

		own.reload()
		self.assertEqual(own.file_url, other.file_url)
		self.assertEqual(self.get_field("qid"), other.file_url)
		self.assertFalse(os.path.exists(frappe.get_site_path(self.expected_url().lstrip("/"))))
		self.assertIn(
			("would repair", own.name, "File", own.name, "file_url", other.file_url, self.expected_url()),
			[row_change(row) for row in rows],
		)

	def test_running_twice_changes_nothing_more(self):
		own, _other = self.make_misdirected_file()

		execute(file_names=[own.name])
		execute(file_names=[own.name])

		own.reload()
		self.assertEqual(own.file_url, self.expected_url())
		copies = [
			name
			for name in os.listdir(frappe.get_site_path("private", "files"))
			if name.startswith("patch-test-report - ")
		]
		self.assertEqual(len(copies), 1)

	def test_without_a_list_it_checks_every_file_the_privacy_patch_changed(self):
		own, _other = self.make_misdirected_file()

		execute()

		own.reload()
		self.assertEqual(own.file_url, self.expected_url())

	def test_the_list_can_come_from_a_csv(self):
		own, _other = self.make_misdirected_file()
		path = os.path.join(tempfile.mkdtemp(), "files.csv")
		self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
		with open(path, "w", newline="", encoding="utf-8-sig") as handle:
			csv.writer(handle).writerows([("file", "file_name"), (own.name, own.file_name)])

		execute(file_list_csv=path)

		own.reload()
		self.assertEqual(own.file_url, self.expected_url())

	def test_a_failing_copy_changes_nothing(self):
		own, other = self.make_misdirected_file()

		with patch(f"{MODULE}.shutil.copy2", side_effect=OSError("disk full")):
			rows = read_log(execute(file_names=[own.name]))

		own.reload()
		self.assertEqual(own.file_url, other.file_url)
		self.assertEqual(self.get_field("qid"), other.file_url)
		self.assertIn(("failed", own.name), [(row["result"], row["file"]) for row in rows])

	def test_a_failed_verification_undoes_the_repair_and_removes_the_copy(self):
		own, other = self.make_misdirected_file()

		with patch.object(Repair, "verify", side_effect=ValueError("wrong copy")):
			execute(file_names=[own.name])

		own.reload()
		self.assertEqual(own.file_url, other.file_url)
		self.assertEqual(self.get_field("qid"), other.file_url)
		self.assertFalse(os.path.exists(frappe.get_site_path(self.expected_url().lstrip("/"))))


def read(file_url):
	with open(frappe.get_site_path(file_url.lstrip("/")), "rb") as handle:
		return handle.read()


def read_log(path):
	with open(path, encoding="utf-8-sig") as handle:
		return list(csv.DictReader(handle))


def row_key(row):
	return (row["result"], row["doctype"], row["name"], row["field"])


def row_change(row):
	return (
		row["result"],
		row["file"],
		row["doctype"],
		row["name"],
		row["field"],
		row["old_value"],
		row["new_value"],
	)


def add_comment(file_name, content):
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "File",
			"reference_name": file_name,
			"content": content,
		}
	).insert(ignore_permissions=True)


def limit_repair_to_test_files(test_case):
	"""Make the repair see only Files named patch-test-*, so the tests never touch real files on the site."""
	remove_test_files("patch-test-", "PATCH-TEST-")
	test_case.addCleanup(remove_test_files, "patch-test-", "PATCH-TEST-")
	log_folder = tempfile.mkdtemp()
	test_case.addCleanup(shutil.rmtree, log_folder, True)
	get_patched_file_names = frappe.get_attr(f"{MODULE}.get_patched_file_names")

	def get_patched_test_file_names():
		return [
			name
			for name in get_patched_file_names()
			if (frappe.db.get_value("File", name, "file_name") or "").startswith("patch-test-")
		]

	for patcher in (
		patch(f"{MODULE}.get_patched_file_names", get_patched_test_file_names),
		# The repair commits after each document; the test must stay inside its own transaction.
		patch("frappe.db.commit"),
		patch(f"{MODULE}.get_log_folder", lambda: log_folder),
	):
		patcher.start()
		test_case.addCleanup(patcher.stop)
