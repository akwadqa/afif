import csv
import os
import shutil
from collections import defaultdict
from urllib.parse import unquote

import frappe
from frappe.utils import now_datetime

DOCUMENT_DOCTYPES = ("Beneficiaries Registration", "Beneficiary Request", "Beneficiary Additional Document")
ATTACH_FIELDTYPES = ("Attach", "Attach Image")
# The report reads this comment to show what the patch changed. Frappe escapes ">" in comments,
# so the arrow is a character that survives.
COMMENT_PREFIX = "Made private by patch: "
COMMENT_ARROW = " → "


def execute(dry_run=False):
	"""Make the public documents of beneficiaries private, and return the path of the change log.

	Works per physical file and does not use File.save: Frappe's save also rewrites every File with the
	same content, and writes the new URL into the attached field without checking what it holds.
	For each public URL used by a beneficiary document:
	- its File records and every field that holds exactly that URL get the private URL;
	- the documents keep their modified date, so list views keep their order;
	- the file (and its thumbnail) is moved to the private folder, or copied when a record of another
	  DocType, such as a donation image, still uses the public file;
	- a name already taken in the private folder gets the document ID added: 'scan - SA-1234-2024.png'.
	A file that fails (missing on disk, or any other error) is left exactly as it was and reported.
	Every change, or with dry_run every change it would make, is written to a CSV log in
	sites/<site>/private/patch_logs. The patch is safe to run again.
	"""
	references = get_field_references()
	urls = sorted(get_file_urls() | set(references))
	converted, failed = 0, []

	with ChangeLog(dry_run) as log:
		for public_url in urls:
			frappe.db.savepoint("make_file_private")
			try:
				conversion = UrlConversion(public_url, references.get(public_url, []))
				if not dry_run:
					conversion.apply()
			except Exception as error:
				# Old data has many oddities; one bad file must not stop the migration.
				frappe.db.rollback(save_point="make_file_private")
				failed.append(f"{public_url}: {type(error).__name__}: {error}")
				log.add_failure(public_url, error)
				continue

			if not dry_run:
				# Approved exception to the no-commit rule: the file is already moved on disk, which no
				# rollback can undo, so its new URL is saved at once. A killed process cannot leave the
				# database and the disk out of step.
				frappe.db.commit()  # nosemgrep
			log.add_changes(conversion.changes)
			converted += 1

	if failed and not dry_run:
		frappe.log_error(title="make_beneficiary_documents_private", message="\n".join(failed))

	result = "would be converted" if dry_run else "converted"
	print(f"make_beneficiary_documents_private: {converted} {result}, {len(failed)} failed. Log: {log.path}")
	return log.path


class UrlConversion:
	"""What making one public URL private changes, worked out before anything is changed."""

	def __init__(self, public_url, references):
		self.public_url = public_url
		self.references = references
		self.source = get_public_path(public_url)

		files = frappe.get_all(
			"File",
			filters={"file_url": public_url},
			fields=["name", "attached_to_doctype", "attached_to_name", "thumbnail_url"],
		)
		self.document_files = [file for file in files if file.attached_to_doctype in DOCUMENT_DOCTYPES]
		# A record outside the beneficiary documents, such as a donation image, keeps the public file.
		self.is_shared = len(self.document_files) < len(files)

		owner = (self.document_files[0].attached_to_name if self.document_files else references[0][1]) or "document"
		self.private_url = get_free_private_url(public_url, owner)
		self.thumbnails = self.get_thumbnails(owner)

	def get_thumbnails(self, owner):
		"""(public URL, path on disk, private URL) of each public thumbnail that exists on disk."""
		thumbnails = []
		for thumbnail_url in {file.thumbnail_url for file in self.document_files if is_public_url(file.thumbnail_url)}:
			try:
				source = get_public_path(thumbnail_url)
			except FileNotFoundError:
				continue  # Nothing on disk to expose.
			thumbnails.append((thumbnail_url, source, get_free_private_url(thumbnail_url, owner)))
		return thumbnails

	@property
	def changes(self):
		"""(doctype, name, field, old value, new value) of every change, for the log."""
		disk_action = "copy" if self.is_shared else "move"
		rows = [("File", file.name, "file_url", self.public_url, self.private_url) for file in self.document_files]
		rows += [(doctype, name, field, self.public_url, self.private_url) for doctype, name, field in self.references]
		rows.append(("Disk", disk_action, "", self.public_url, self.private_url))
		for thumbnail_url, _source, private_url in self.thumbnails:
			rows += [
				("File", file.name, "thumbnail_url", thumbnail_url, private_url)
				for file in self.document_files
				if file.thumbnail_url == thumbnail_url
			]
			rows.append(("Disk", disk_action, "", thumbnail_url, private_url))
		return rows

	def apply(self):
		for file in self.document_files:
			frappe.db.set_value("File", file.name, {"file_url": self.private_url, "is_private": 1})
			add_patch_comment(file.name, f"{COMMENT_PREFIX}{self.public_url}{COMMENT_ARROW}{self.private_url}")

		for doctype, name, fieldname in self.references:
			frappe.db.set_value(doctype, name, fieldname, self.private_url, update_modified=False)

		for thumbnail_url, _source, private_url in self.thumbnails:
			for file in self.document_files:
				if file.thumbnail_url == thumbnail_url:
					frappe.db.set_value("File", file.name, "thumbnail_url", private_url, update_modified=False)

		transfers = DiskTransfers()
		try:
			transfers.transfer(self.source, get_private_path(self.private_url), copy=self.is_shared)
			for _thumbnail_url, source, private_url in self.thumbnails:
				transfers.transfer(source, get_private_path(private_url), copy=self.is_shared)
		except Exception:
			transfers.undo()
			raise


class ChangeLog:
	"""CSV of every change, written as it happens so it survives a stopped run."""

	COLUMNS = ("result", "doctype", "name", "field", "old_value", "new_value", "error")

	def __init__(self, dry_run):
		self.result = "would change" if dry_run else "changed"
		suffix = "-dry-run" if dry_run else ""
		self.path = os.path.join(
			get_log_folder(), f"make_beneficiary_documents_private-{now_datetime():%Y%m%d-%H%M%S}{suffix}.csv"
		)

	def __enter__(self):
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		# utf-8-sig so Excel shows Arabic file names correctly.
		self.handle = open(self.path, "w", newline="", encoding="utf-8-sig")
		self.writer = csv.writer(self.handle)
		self.writer.writerow(self.COLUMNS)
		return self

	def __exit__(self, *exc_info):
		self.handle.close()

	def add_changes(self, rows):
		for row in rows:
			self.writer.writerow((self.result, *row, ""))
		self.handle.flush()

	def add_failure(self, public_url, error):
		self.writer.writerow(("failed", "", "", "", public_url, "", f"{type(error).__name__}: {error}"))
		self.handle.flush()


def get_log_folder():
	# Outside the files folders, so the web server never serves it.
	return frappe.get_site_path("private", "patch_logs")


def get_file_urls():
	return {
		file.file_url
		for file in frappe.get_all(
			"File",
			filters={"attached_to_doctype": ["in", DOCUMENT_DOCTYPES], "file_url": ["like", "/files/%"]},
			fields=["file_url"],
		)
	}


def get_field_references():
	"""Map each public URL to the (doctype, name, fieldname) of every Attach field that holds it.

	Covers fields that have no File record of their own, and the rows of the additional documents table.
	"""
	references = defaultdict(list)
	for doctype in DOCUMENT_DOCTYPES:
		for df in frappe.get_meta(doctype).get("fields", {"fieldtype": ("in", ATTACH_FIELDTYPES)}):
			for row in frappe.get_all(
				doctype, filters={df.fieldname: ["like", "/files/%"]}, fields=["name", df.fieldname]
			):
				references[row[df.fieldname]].append((doctype, row.name, df.fieldname))
	return references


def get_free_private_url(public_url, owner):
	"""The same name in the private folder, else 'name - <document ID>', else 'name - <document ID> (2)'."""
	directory, filename = os.path.split(public_url.removeprefix("/files/"))
	stem, extension = os.path.splitext(filename)
	names = [filename] + [
		f"{stem} - {owner}{extension}" if number == 1 else f"{stem} - {owner} ({number}){extension}"
		for number in range(1, 1000)
	]
	for name in names:
		url = "/private/files/" + "/".join(part for part in (directory, name) if part)
		# Also free in the database: a record whose file is missing must not get another file's content.
		if not os.path.exists(get_private_path(url)) and not frappe.db.exists("File", {"file_url": url}):
			return url

	raise FileExistsError(f"No free private name for {public_url}")


def get_public_path(public_url):
	relative = public_url.removeprefix("/files/")
	for candidate in dict.fromkeys((relative, unquote(relative))):
		path = get_site_files_path("public", candidate)
		if os.path.exists(path):
			return path
	raise FileNotFoundError(f"Cannot find {public_url} on disk")


def get_private_path(private_url):
	return get_site_files_path("private", private_url.removeprefix("/private/files/"))


def get_site_files_path(folder, relative):
	base = os.path.realpath(frappe.get_site_path(folder, "files"))
	path = os.path.realpath(os.path.join(base, relative))
	if not path.startswith(base + os.sep):
		raise ValueError(f"{relative} is outside the {folder} files folder")
	return path


def is_public_url(url):
	return bool(url) and url.startswith("/files/")


def add_patch_comment(file_name, content):
	# System record written by the patch, not by a user.
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "File",
			"reference_name": file_name,
			"content": content,
		}
	).insert(ignore_permissions=True)


class DiskTransfers:
	"""Moves or copies files, and puts them back when a later step fails."""

	def __init__(self):
		self.done = []

	def transfer(self, source, target, copy):
		if os.path.exists(target):
			raise FileExistsError(f"{target} already exists")

		os.makedirs(os.path.dirname(target), exist_ok=True)
		if copy:
			shutil.copy2(source, target)
		else:
			shutil.move(source, target)
		self.done.append((source, target, copy))

	def undo(self):
		for source, target, copy in reversed(self.done):
			if copy:
				os.remove(target)
			else:
				shutil.move(target, source)
