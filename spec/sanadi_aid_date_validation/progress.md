# Progress: Check aid dates before Sanadi

| Phase | Status | Commits |
|---|---|---|
| 1. Date checks, real reason, installments | done | fix(sanadi): show Sanadi's reason instead of its generic error message; fix(beneficiary-aid): check the aid dates before sending it to Sanadi; fix(beneficiary-aid): send no installments for a One Time aid; fix(beneficiary-aid): set the approval date to the day of approval, then revert(beneficiary-aid): keep the typed approval date; feat(i18n): add Arabic translations for the aid date checks; test(beneficiary-aid): cover the aid date checks and Sanadi's reason |

## Deviations

- The approval date was first set to today on approval and made read-only. This was reverted: the approval date stays typed by hand and mandatory in Under Processing. The date checks block a wrong value.
- The `eo` reason is read in the shared `get_sanadi_failure_reason`, so registration approval errors show it too.
- `test_scholarship_decision` now uses today's dates for its aid, because its fixed approval date is before the request's Sanadi creation date.
- The tests call the hooks directly. Rollback of a blocked approval is Frappe's normal behaviour for a `ValidationError`, already covered by `test_sanadi_approval_failure`.
- Review fix (PR #14): Sanadi sends the code as `ec` at the top level of its answer, and as `lookupKey` inside `eo`. The first version read `eo.ec`, so the reason showed `(None)`, and the tests did not catch it because their fake answer had `ec` inside `eo`. The reason now uses `ec`, then `eo.lookupKey`, and shows no brackets when both are missing. The fake answer is now Sanadi's real answer on Ben-Aid-2774.

## Open issues

- **Tests run on `afif.akwad.qa` (16/12/2026)**, with the app switched to this branch for the run and then switched back to `fix/beneficiary-delete-files-on-clear`:
  - `afif.tests.test_sanadi_aid_approval`: 12 passed. With each fix undone, its tests fail. Two of these tests covered the reverted approval-date change and were removed.
  - After the revert (16/12/2026): `test_sanadi_aid_approval` 10 passed, `test_scholarship_decision` 19 passed.
  - `afif.api.test_scholarship_decision`: 19 passed.
  - `afif.tests.test_sanadi_approval_failure`: fails with "Workflow State transition not allowed from Draft to Accepted". It fails the same way on `master`, so it is a staging workflow problem, not this change.
- **After the review fix (16/12/2026), on `afif.akwad.qa`:** `test_sanadi_aid_approval` 12 passed (4 of them failed before the fix, showing `(None)`), `test_scholarship_decision` 19 passed. `test_sanadi_approval_failure` still fails with the same workflow error, raised while the test sets up its registration, before any Sanadi code runs.
- **Known limit:** `sanadi_creation_date` comes from the server's local time (`datetime.now()`). Between midnight and 3 AM Qatar time it can be one day ahead of Sanadi's UTC date, which would make the 3049 check one day stricter than Sanadi.
- **Deploy needs** `migrate` (new field) and `bench restart` (sudo).
- **Not changed here:** `new_aid_request` calls Sanadi on every save of an Approved aid, not only on the approval.
