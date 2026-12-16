# Progress: Check aid dates before Sanadi

| Phase | Status | Commits |
|---|---|---|
| 1. Date checks, real reason, installments, approval date | done, tests not run yet | fix(sanadi): show Sanadi's reason instead of its generic error message; fix(beneficiary-aid): check the aid dates before sending it to Sanadi; fix(beneficiary-aid): send no installments for a One Time aid; fix(beneficiary-aid): set the approval date to the day of approval; feat(i18n): add Arabic translations for the aid date checks; test(beneficiary-aid): cover the aid date checks and Sanadi's reason |

## Deviations

- `approval_date` was mandatory in Under Processing. A read-only field cannot stay mandatory, so that rule was removed.
- The `eo` reason is read in the shared `get_sanadi_failure_reason`, so registration approval errors show it too.
- `test_scholarship_decision` now uses today's dates for its aid, because its fixed approval date is before the request's Sanadi creation date.
- The tests call the hooks directly. Rollback of a blocked approval is Frappe's normal behaviour for a `ValidationError`, already covered by `test_sanadi_approval_failure`.

## Open issues

- **Tests not run.** `afif.akwad.qa` has `allow_tests: false`, and its afif app is checked out on another branch.
- **Deploy needs** `migrate` (new field, read-only approval date) and `bench restart` (sudo).
- **Not changed here:** `new_aid_request` calls Sanadi on every save of an Approved aid, not only on the approval.
