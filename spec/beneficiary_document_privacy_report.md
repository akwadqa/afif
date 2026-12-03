# Beneficiary Document Privacy Report: Plan

**Why:** the patch `make_beneficiary_documents_private` moves files and changes their URLs in bulk.
We need to see exactly what it changed, and which files it could not change.

**Report name:** `Beneficiary Document Privacy`
**Type:** Script Report (Python + JS), module `Afif`, ref doctype `File`
**Location:** `afif/afif/report/beneficiary_document_privacy/`
**Roles:** System Manager only (the files are beneficiary documents).
**Link columns:** open the linked document in a new browser tab.

---

## 1. Patch change: log every file

For each File the patch converts, add an Info `Comment` on that File: `Made private: /files/x -> /private/files/x`.
Each failed file already goes to the Error Log. The patch also logs its totals (converted / skipped / failed).
This gives the exact old URL. It cannot be rebuilt later from the File alone.

## 2. Filters

| Filter | Fieldname | Type | Default |
|---|---|---|---|
| Document Type | `attached_to_doctype` | Select: all three beneficiary DocTypes | all |
| Result | `result` | Select: All / Converted by patch / Still public / Private (not by patch) | All |
| Changed Since | `changed_since` | Datetime | blank |

## 3. Columns

| Column | Source |
|---|---|
| File | `File.name` (link) |
| Attached To DocType / Name / Field | `File.attached_to_*` (name is a link) |
| Registration Status | `workflow_state` of the registration (for registrations, to check statuses are unchanged) |
| Private | `File.is_private` |
| Result | `Converted by patch` (has the patch comment), `Still public` (needs attention), `Private (not by patch)` |
| Old URL | from the patch comment, else blank |
| Current URL | `File.file_url` |
| Disk | `Found` / `Missing` (checks the file exists in the private or public folder) |
| Modified | `File.modified` |

Summary above the table: totals by Result.

## 4. Files to touch

- `afif/patches/make_beneficiary_documents_private.py`: log each converted file.
- `afif/afif/report/beneficiary_document_privacy/` (`.json`, `.py`, `.js`).
- `afif/tests/test_beneficiary_document_privacy_report.py`.

## 5. Limits

- Files converted **before** this change (the staging run on 2026-12-03) have no patch comment. The report shows them as
  `Private (not by patch)` unless they were changed since the `Changed Since` time. Use `Changed Since` with the patch time
  to find them. Their old URL is the same file name under `/files/`.
- The report does not show registration status changes. Use the Version log for that. The status column only shows the current value.

## 6. Open questions

1. System Manager only, or also Supervisor?
2. Is a Comment on each File fine for the log, or do you prefer a log DocType (heavier)?
