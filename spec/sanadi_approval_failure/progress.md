# Progress: Block approval when the Sanadi call fails

| Phase | Status | Commits |
|---|---|---|
| 1. Block approval and keep the status | done, tests not run yet | fix: block approval when the Sanadi call fails; feat(i18n): add Arabic translation for the Sanadi approval error; test: cover a Sanadi failure blocking the approval |

## Deviations

- The existing "authentication fails" case in `test_scholarship_decision` now expects `SanadiRegistrationError`. It used to expect `ScholarshipCascadeError`, which was only a safety net for the silent failure.

## Open issues

- **Tests not run.** No site with the app installed was available. Run `bench --site <site> run-tests --app afif`.
- **Python changes need `bench restart` (sudo)** before the live site enforces the check.
- **A 200 answer without `SAVED` now blocks the approval.** Check with the Sanadi team that a successful call always answers `SAVED`.
- **Not changed here:** every save of an Accepted registration still resets `registration_acceptance_date`.
- **Not changed here:** the Sanadi requests have no timeout, so a hanging Sanadi still hangs the approval.
