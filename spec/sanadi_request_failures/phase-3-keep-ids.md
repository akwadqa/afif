# Phase 3: keep the ids after a rollback, declaration warning

## Goal

A request or beneficiary created in Sanadi keeps its id in Afif even when the rest of the save
fails (D4, D5), and a failed declaration upload only warns (D6).

## Scope

- A helper that registers a `frappe.db.after_rollback` callback writing given fields with
  `frappe.db.set_value` and committing.
- Used by `new_subvention_request` after the create, and by `create_new_beneficiary` after the
  beneficiary is saved.
- The declaration upload warns instead of blocking.

## Tests

1. The create succeeds and a later step of the same save fails: the status is rolled back,
   `request_id` and the other three fields are kept; the retry does not call the create.
2. Scholarship cascade: the beneficiary is created, the request create fails; `ben_id` is kept,
   the registration is not Accepted; the retry uses the update path and succeeds.
3. The declaration upload fails: the status changes, `request_id` is saved, the warning is shown.
4. `keep_after_rollback` writes the values without changing `modified`, and commits once.

## Done when

Tests pass; committed; `progress.md` updated. The tests replace the commit of the callback, so they
never commit test data to the dev database.
