import csv
import hashlib
import os
import shutil
from collections import defaultdict

import frappe
from frappe.utils import now_datetime

from afif.patches.make_beneficiary_documents_private import (
	ATTACH_FIELDTYPES,
	COMMENT_ARROW,
	COMMENT_PREFIX,
	get_log_folder,
	get_private_path,
)

REPAIR_COMMENT_PREFIX = "Repaired by patch: "


def execute(dry_run=False, file_names=None, file_list_csv=None):
	"""Point each File that make_beneficiary_documents_private gave another upload's file back to its own content.

	That patch matched URLs with the database collation, which ignores case, trailing spaces and some Unicode
	differences. A URL such as /files/AHMED ID.pdf therefore also took the File records of /files/ahmed id.pdf,
	and those records now point to the other upload. The content_hash (MD5) recorded at upload is the proof
	of what each File should hold:
	- a File whose file on disk does not match its MD5 is wrong; one that matches is left alone;
	- when its own Attach field already shows a private file with that MD5, the File gets the field's URL,
	  so the two stay in step and no duplicate is made;
	- otherwise the file on disk with the same size and MD5 is copied, never moved, to a new name
	  'name - <document ID>' in private/files, and the File gets the new URL; its Attach field gets it too
	  when the field shows the same wrong file and no File of that document owns that content;
	- no existing file is changed or removed;
	- nothing changes the modified date of a document or File.
	A File with no recorded MD5, or whose content cannot be found on disk, is left as it is and reported.
	Every change is verified and written, before and after, to a CSV log in sites/<site>/private/patch_logs.

	Without file_names or file_list_csv (a CSV with a 'file' column), it checks every File the privacy
	patch changed. It is safe to run again.

	Not in patches.txt, so migrate never runs it: run it by hand with bench execute, after a dry run.
	"""
	requested = get_requested_file_names(file_names, file_list_csv)
	disk = DiskIndex()
	reserved_urls = set()
	repaired, skipped, failed = 0, 0, []

	with RepairLog(dry_run) as log:
		groups = defaultdict(list)
		files_to_check = get_files_to_check(requested)
		for name in sorted(set(requested) - {file.name for file in files_to_check}):
			log.add("skipped", frappe._dict(name=name), "File", name, "", "", "", "", "No File with this ID")
			skipped += 1

		for file in files_to_check:
			try:
				problem = find_problem(file, disk)
			except Exception as error:
				# One unreadable file must not stop the others.
				failed.append(f"{file.name}: {type(error).__name__}: {error}")
				log.add_file("failed", file, note=f"{type(error).__name__}: {error}")
				continue
			if problem is None:
				if requested:
					log.add_file("correct", file, note="MD5 matches")
				continue
			if problem.source is None:
				log.add_file("skipped", file, note=problem.reason)
				skipped += 1
				continue
			file.source = problem.source
			file.wrong_md5 = problem.wrong_md5
			groups[(file.content_hash, file.attached_to_doctype, file.attached_to_name)].append(file)

		for files in groups.values():
			frappe.db.savepoint("repair_file_content")
			repair = None
			try:
				repair = Repair(files, disk, reserved_urls)
				if not dry_run:
					repair.apply()
					repair.verify()
			except Exception as error:
				frappe.db.rollback(save_point="repair_file_content")
				if repair:
					repair.remove_copy()
				for file in files:
					failed.append(f"{file.name}: {type(error).__name__}: {error}")
					log.add_file(
						"failed", file, repair.new_url if repair else "", f"{type(error).__name__}: {error}"
					)
				continue

			if not dry_run:
				# Same exception to the no-commit rule as make_beneficiary_documents_private: the copy is
				# already on disk, so its URL is saved at once.
				frappe.db.commit()  # nosemgrep
			repair.log_changes(log)
			repaired += len(files)

	if failed and not dry_run:
		frappe.log_error(title="repair_beneficiary_files_with_wrong_content", message="\n".join(failed))

	result = "would be repaired" if dry_run else "repaired"
	print(
		f"repair_beneficiary_files_with_wrong_content: {repaired} {result}, {skipped} skipped, "
		f"{len(failed)} failed. Log: {log.path}"
	)
	return log.path


def get_requested_file_names(file_names, file_list_csv):
	if isinstance(file_names, str):
		names = [name.strip() for name in file_names.split(",")]
	else:
		names = list(file_names or [])
	if file_list_csv:
		with open(file_list_csv, encoding="utf-8-sig") as handle:
			names += [row["file"].strip() for row in csv.DictReader(handle) if row.get("file")]
	return list(dict.fromkeys(name for name in names if name))


def get_files_to_check(requested):
	names = requested or get_patched_file_names()
	if not names:
		return []
	return frappe.get_all(
		"File",
		filters={"name": ["in", names]},
		fields=[
			"name",
			"file_name",
			"file_url",
			"file_size",
			"content_hash",
			"attached_to_doctype",
			"attached_to_name",
			"attached_to_field",
		],
		order_by="name asc",
	)


def get_patched_file_names():
	"""The Files that make_beneficiary_documents_private changed: it left a comment on each."""
	return frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "File",
			"comment_type": "Info",
			"content": ["like", f"{COMMENT_PREFIX}%"],
		},
		pluck="reference_name",
		distinct=True,
	)


class Problem:
	def __init__(self, reason, source=None, wrong_md5=None):
		self.reason = reason
		self.source = source
		self.wrong_md5 = wrong_md5


def find_problem(file, disk):
	"""None when the File holds its own content, else why it is wrong and where its own content is."""
	if not file.content_hash:
		return Problem("No MD5 recorded for this File, so its content cannot be verified")
	if not (file.file_url or "").startswith("/private/files/"):
		return Problem("Not a private file")

	path = get_private_path(file.file_url)
	wrong_md5 = disk.md5(path) if os.path.isfile(path) else None
	if wrong_md5 == file.content_hash:
		return None

	source = disk.find(file.content_hash, file.file_size, file.file_name)
	if not source:
		return Problem(
			f"No file on disk matches the recorded MD5 (current file MD5: {wrong_md5 or 'missing'})"
		)
	return Problem("", source, wrong_md5)


class Repair:
	"""Point one document's Files that should hold the same content back to that content, and fix their fields.

	A File whose own Attach field already shows a private file with its MD5 gets that URL, so the File and the
	field stay in step and no duplicate is made. The others share that URL too, or one new copy of the content
	when no field of the document shows it.
	"""

	def __init__(self, files, disk, reserved_urls):
		self.files = files
		self.disk = disk
		self.content_hash = files[0].content_hash
		self.source = files[0].source
		self.copied_to = None
		self.new_url = None

		self.targets = {file.name: self.get_verified_field_url(file) for file in files}
		verified_urls = [url for url in self.targets.values() if url]
		self.files_without_url = [file for file in files if not self.targets[file.name]]
		self.needs_copy = bool(self.files_without_url) and not verified_urls
		if verified_urls:
			# Another field of this document already shows a verified private copy: share it.
			self.new_url = verified_urls[0]
		elif self.needs_copy:
			first = self.files_without_url[0]
			owner = get_document_id(first.attached_to_doctype, first.attached_to_name)
			self.new_url = get_free_private_url(
				first.file_name or os.path.basename(self.source), owner, reserved_urls
			)
			reserved_urls.add(self.new_url)
		for file in self.files_without_url:
			self.targets[file.name] = self.new_url
		self.field_changes, self.fields_left = self.plan_fields()

	def get_verified_field_url(self, file):
		"""The private URL the File's Attach field holds, when that file has the File's MD5."""
		df = get_attach_field(file)
		if not df:
			return None
		value = frappe.db.get_value(file.attached_to_doctype, file.attached_to_name, df.fieldname)
		if not value or value == file.file_url or not value.startswith("/private/files/"):
			return None
		try:
			path = get_private_path(value)
		except ValueError:
			return None
		if os.path.isfile(path) and self.disk.md5(path) == self.content_hash:
			return value
		return None

	def plan_fields(self):
		"""(doctype, name, field, old value) to update, and (doctype, name, field, value, reason) left alone."""
		changes, left = [], []
		for file in self.files:
			if not (file.attached_to_doctype and file.attached_to_name and file.attached_to_field):
				continue
			reference = (file.attached_to_doctype, file.attached_to_name, file.attached_to_field)
			if reference in [change[:3] for change in changes] + [entry[:3] for entry in left]:
				continue

			if not get_attach_field(file):
				left.append((*reference, "", "Not an Attach field; its rows have their own File records"))
				continue

			value = frappe.db.get_value(*reference)
			if value == self.targets[file.name]:
				left.append((*reference, value, "The field already shows this File's content"))
			elif value != file.file_url:
				left.append((*reference, value, "The field holds another file"))
			elif document_owns_content(file.attached_to_doctype, file.attached_to_name, value, self.disk):
				left.append((*reference, value, "A File of this document owns the file the field shows"))
			else:
				changes.append((*reference, value))
		return changes, left

	def apply(self):
		if self.needs_copy:
			target = get_private_path(self.new_url)
			if os.path.exists(target):
				raise FileExistsError(f"{target} already exists")
			os.makedirs(os.path.dirname(target), exist_ok=True)
			shutil.copy2(self.source, target)
			self.copied_to = target

		for file in self.files:
			target_url = self.targets[file.name]
			frappe.db.set_value(
				"File", file.name, {"file_url": target_url, "is_private": 1}, update_modified=False
			)
			add_repair_comment(
				file.name, f"{REPAIR_COMMENT_PREFIX}{file.file_url}{COMMENT_ARROW}{target_url}"
			)

		for doctype, name, fieldname, _old_value in self.field_changes:
			frappe.db.set_value(doctype, name, fieldname, self.new_url, update_modified=False)

	def verify(self):
		for file in self.files:
			target_url = self.targets[file.name]
			saved_url = frappe.db.get_value("File", file.name, "file_url")
			if saved_url != target_url:
				raise ValueError(f"File {file.name} has {saved_url}, expected {target_url}")
			target_md5 = md5_of(get_private_path(target_url))
			if target_md5 != self.content_hash:
				raise ValueError(f"{target_url} has MD5 {target_md5}, expected {self.content_hash}")
		for doctype, name, fieldname, _old_value in self.field_changes:
			saved_value = frappe.db.get_value(doctype, name, fieldname)
			if saved_value != self.new_url:
				raise ValueError(f"{doctype} {name} {fieldname} has {saved_value}, expected {self.new_url}")

	def remove_copy(self):
		# Only the copy this repair made; every file that was there before stays.
		if self.copied_to and os.path.exists(self.copied_to):
			os.remove(self.copied_to)

	def log_changes(self, log):
		first = self.files[0]
		if self.needs_copy:
			log.add(
				log.result,
				first,
				"Disk",
				"copy",
				"",
				path_to_url(self.source),
				self.new_url,
				self.content_hash,
				"",
			)
		for file in self.files:
			if file.name not in {without.name for without in self.files_without_url}:
				note = "Uses the file its field already shows"
			elif self.needs_copy:
				note = "Uses the new copy"
			else:
				note = "Uses the copy another field of this document already shows"
			log.add_file(
				log.result,
				file,
				self.targets[file.name],
				f"{note}; the old file has MD5 {file.wrong_md5 or 'missing'}",
			)
		for doctype, name, fieldname, old_value in self.field_changes:
			log.add(
				log.result,
				first,
				doctype,
				name,
				fieldname,
				old_value,
				self.new_url,
				"",
				"The field showed the wrong file",
			)
		for doctype, name, fieldname, value, reason in self.fields_left:
			log.add("field left", first, doctype, name, fieldname, value, "", "", reason)


def get_attach_field(file):
	"""The File's attached_to_field when it is an Attach field of its document."""
	if not (file.attached_to_doctype and file.attached_to_name and file.attached_to_field):
		return None
	df = frappe.get_meta(file.attached_to_doctype).get_field(file.attached_to_field)
	return df if df and df.fieldtype in ATTACH_FIELDTYPES else None


class DiskIndex:
	"""Files in public/files and private/files by size, with their MD5 worked out once and only when needed."""

	def __init__(self):
		self.hashes = {}
		self.by_size = None
		self.by_name = None

	def md5(self, path):
		if path not in self.hashes:
			self.hashes[path] = md5_of(path)
		return self.hashes[path]

	def find(self, content_hash, size, file_name):
		"""A file whose MD5 is content_hash: same name first, then public (the upload) before private."""
		self.build()
		name = (file_name or "").casefold()
		same_size = set(self.by_size.get(size, [])) if size else set()
		# The recorded size can be wrong on old records; a file with the same name may still match.
		same_name = set(self.by_name.get(name, [])) - same_size

		def preference(path):
			return (os.path.basename(path).casefold() != name, is_private_path(path), path)

		for candidates in (same_size, same_name):
			for path in sorted(candidates, key=preference):
				if self.md5(path) == content_hash:
					return path
		return None

	def build(self):
		if self.by_size is not None:
			return
		self.by_size, self.by_name = defaultdict(list), defaultdict(list)
		for folder in ("public", "private"):
			for directory, _subdirectories, names in os.walk(get_files_folder(folder)):
				for name in names:
					path = os.path.join(directory, name)
					if os.path.islink(path) or not os.path.isfile(path):
						continue
					self.by_size[os.path.getsize(path)].append(path)
					self.by_name[name.casefold()].append(path)


class RepairLog:
	"""CSV of every repair, before and after, written as it happens so it survives a stopped run."""

	COLUMNS = ("result", "file", "doctype", "name", "field", "old_value", "new_value", "md5", "note")

	def __init__(self, dry_run):
		self.result = "would repair" if dry_run else "repaired"
		suffix = "-dry-run" if dry_run else ""
		self.path = os.path.join(
			get_log_folder(),
			f"repair_beneficiary_files_with_wrong_content-{now_datetime():%Y%m%d-%H%M%S}{suffix}.csv",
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

	def add(self, result, file, doctype, name, field, old_value, new_value, md5, note):
		self.writer.writerow((result, file.name, doctype, name, field, old_value, new_value, md5, note))
		self.handle.flush()

	def add_file(self, result, file, new_value="", note=""):
		self.add(
			result, file, "File", file.name, "file_url", file.file_url, new_value, file.content_hash, note
		)


def document_owns_content(doctype, name, file_url, disk):
	"""Whether a File of the document (or of its parent or child rows) is verified to hold file_url's content."""
	path = get_private_path(file_url) if file_url.startswith("/private/files/") else None
	if not path or not os.path.isfile(path):
		return False
	content_hash = disk.md5(path)

	for owner_doctype, owner_name in get_document_family(doctype, name):
		for file in frappe.get_all(
			"File",
			filters={"attached_to_doctype": owner_doctype, "attached_to_name": owner_name},
			fields=["file_url", "content_hash"],
		):
			# Compared in Python: the database collation would also match another spelling of the URL.
			if file.file_url == file_url and file.content_hash == content_hash:
				return True
	return False


def get_document_family(doctype, name):
	"""The document and its child table rows; for a child row, its parent and the parent's rows."""
	if frappe.get_meta(doctype).istable:
		parent = frappe.db.get_value(doctype, name, ["parenttype", "parent"], as_dict=True)
		if not parent or not parent.parent:
			return [(doctype, name)]
		doctype, name = parent.parenttype, parent.parent

	family = [(doctype, name)]
	for df in frappe.get_meta(doctype).get_table_fields():
		family += [
			(df.options, row)
			for row in frappe.get_all(
				df.options, filters={"parenttype": doctype, "parent": name}, pluck="name"
			)
		]
	return family


def get_document_id(doctype, name):
	"""The ID to name the copy after: the parent's for a child table row."""
	if doctype and name and frappe.get_meta(doctype).istable:
		return frappe.db.get_value(doctype, name, "parent") or name
	return name or "document"


def get_free_private_url(file_name, owner, reserved_urls):
	"""'name - <document ID>' in private/files, else 'name - <document ID> (2)', free in every spelling."""
	stem, extension = os.path.splitext(os.path.basename(file_name))
	stem = stem.strip() or "file"
	taken_on_disk = {name.casefold() for name in os.listdir(get_files_folder("private"))}
	reserved = {url.casefold() for url in reserved_urls}

	for number in range(1, 1000):
		suffix = owner if number == 1 else f"{owner} ({number})"
		name = f"{stem} - {suffix}{extension}"
		url = f"/private/files/{name}"
		# The database check uses the collation, so it also refuses another spelling of the same name.
		if (
			name.casefold() not in taken_on_disk
			and url.casefold() not in reserved
			and not frappe.db.exists("File", {"file_url": url})
		):
			get_private_path(url)  # Refuses a name that leaves the private files folder.
			return url

	raise FileExistsError(f"No free private name for {file_name}")


def add_repair_comment(file_name, content):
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


def get_files_folder(folder):
	return os.path.realpath(frappe.get_site_path(folder, "files"))


def is_private_path(path):
	return path.startswith(get_files_folder("private") + os.sep)


def path_to_url(path):
	if is_private_path(path):
		return "/private/files/" + os.path.relpath(path, get_files_folder("private"))
	return "/files/" + os.path.relpath(path, get_files_folder("public"))


def md5_of(path):
	digest = hashlib.md5(usedforsecurity=False)
	with open(path, "rb") as handle:
		for chunk in iter(lambda: handle.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()
