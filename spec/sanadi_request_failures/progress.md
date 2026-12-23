# Progress

| Phase | Status | Commits |
|---|---|---|
| Spec | done | `docs(spec)` |
| 1. Shared helpers and the create step | done | `fix(sanadi)` |
| 2. Approve, cancel and the aid | done | `fix(sanadi)` |
| 3. Keep the ids after a rollback, declaration warning | done | `fix(sanadi)`, `test(sanadi)` |
| 4. Release and deploy | in progress: PR open, deploy by DevOps after review | |

Phases 1 to 3 change the same functions of `afif/hooks_call.py`, and were built together as asked
(21/12/2026). They are in one code commit; the tests and the Arabic messages have their own commits.

## Notes

- 21/12/2026: investigation of Ben-Aid-2904. Production data checked read only: 11 requests since
  1 Nov 2026 are past the Supervisor without a Sanadi id; `Review` sent 8 requests back in 2026;
  no scholarship request in production yet; no Approved aid edited after its approval since June.
- The recovery of the 7 requests is on hold (coordinator, 21/12/2026).
- **Deviation from the plan (D7):** rejecting a request without a Sanadi id goes on without a
  Sanadi call instead of being blocked. There is nothing to cancel in Sanadi, and blocking would
  leave such a request (REQ6721) stuck.
- **Deviation (D9, D10):** failures are logged with `defer_insert=True`, so the log survives the
  rollback; every Sanadi call has a `(10, 30)` s timeout. The debug logs of the successful login,
  which held the token, are removed.
- **Existing test changed:** in `test_scholarship_decision`, "authentication fails" now expects
  `SanadiRequestError`. The request's active-request check logs in first, during validation, and
  it used to ignore a failed login. The checks after the error are unchanged and pass.
- The tests fake Sanadi. The team disabled the Sanadi integration of `afif.akwad.qa`; its four
  settings records still show the production URL.

## Test results (21/12/2026, `afif.akwad.qa`)

- `test_sanadi_request_failure`: 23 passed.
- `test_sanadi_aid_approval`: 12 passed. `test_scholarship_decision`: 19 passed.
- Without the fix, 9 of the new tests fail: the status-change checks, the ids kept after a rollback
  (request and scholarship beneficiary), and the create refusal (checked by reverting those parts).
- Full app: 180 tests, 10 errors, all of them already failing on `master` without this change:
  - `test_sanadi_approval_failure` (9): its setup fails with "Workflow State transition not allowed
    from Draft to Accepted", as recorded in `spec/sanadi_approval_failure`.
  - `test_repair_beneficiary_files_with_wrong_content.test_every_existing_file_is_kept` (1): a file
    missing on the dev site (`patch-test-report.txt`).
- `allow_tests` was switched on for the run and back off afterwards.

## Open issues

- OQ1 in [plan.md](plan.md): approving again after a `Review`.
- Deploy: `bench restart` on production after the release (web server preloads the code). No
  migrate needed for this change.
