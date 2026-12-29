# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 0. Payment status sync fixes | moved to branch `fix/dibsy-status-sync` (`spec/dibsy_status_sync`) | |
| 1. Tracer bullet (manual charge) | in progress: code done, waiting for bench tests and the Dibsy sandbox | `1723a1e`, `d3fb0fa`, `c115dc0`, `0d6af62`, `c431f8a`, `88f703e`, `4af36af`, `b101112`, `1bbd902` |
| 2. Scheduling, cycles and reminders | in progress: code done, waiting for bench tests, the Dibsy sandbox and the sending channels | `2b294fc`, `279174e`, `3cc2600`, `fd6e084`, `463a796`, `b0ce15d`, `6b05361`, `96caa9b`, `a57d249` |
| 3. Failed payments, retries and card expiry | in progress | |
| 4. Cancellation and self-service | todo | |

## Deviations

- 2026-12-29: plan reconciled with the Dibsy docs (Payments, Customers, Card tokens, How payments work, On-demand payments, Dibsy.JS, Webhooks, Status changes, Errors). Our backend schedules. Recurring is cards only, through Dibsy.JS. Consent is recorded.
- 2026-12-29: product decisions recorded in the plan (cycles, all projects, until cancelled, stop on project close, retries, reminders, cancel-only self-service by SMS/email).
- 2026-12-29: phase 0 added. The webhook always answers 200, so Dibsy never retries a failed one. Pending donations are never re-checked, and `settled` maps to Pending.

- 2026-12-29: phase 1 is built on `fix/dibsy-status-sync` (PR #17), merged into this branch (`019318a`). Merge `master` in again once #17 is merged.
- 2026-12-29 (phase 1): `Daily` stays in the Donation frequency options, hidden in Desk and refused by the API, so older donations that have it still save.
- 2026-12-29 (phase 1): the project check of `create_donation` moved to `get_open_project()` in `donation_project.py`, so **Charge now** refuses closed projects and amounts above what is still needed.
- 2026-12-29 (phase 1): the card form is its own component (`DibsyCardForm.vue`, `utils/dibsy.js`), which wasn't in the phase's file list.
- 2026-12-29 (phase 1): if Dibsy refuses a charge request (4xx), no payment exists and the Donation is `Failed`. On a timeout or a 5xx the payment may exist, so the Donation stays `Pending` without a payment id. This blocks further charges until an admin checks it in Dibsy. Reconciliation can't catch it up, because it needs the payment id.
- 2026-12-29 (phase 1): `next_charge_date` isn't set yet; that comes with the scheduling rules in phase 2.
- 2026-12-29 (phase 1): the card form follows the Dibsy.JS page: an error under each field from its `change` event, typography passed to `createComponent`, and the `.dibsy-component` state classes styled. The locale is still `en_US`, so Dibsy's field errors are in English on the Arabic site, because the page doesn't list the other locales.
- 2026-12-29: all decisions in the plan are approved, including the proposed ones (P6 due dates included).
- 2026-12-29 (phase 2): decisions recorded in [phase-2-scheduling.md](phase-2-scheduling.md#decisions-2026-12-29): a 09:00 cron, at most one attempt a day, an unpublished project is skipped (not stopped), a `404` on the token void counts as voided, and the manage link is in reminders before its page exists (phase 4).
- 2026-12-29 (phase 2): new `language` field on `Recurring Donation` (not in the original data model). `create_donation` takes `lang`, and the dialog sends it.
- 2026-12-29 (phase 2): a failed scheduled charge keeps `next_charge_date`, so the job tries again the next day until phase 3 adds the retry policy.
- 2026-12-29 (phase 2): `void_card_token()` and `RecurringDonation.stop()` were planned for phase 4 and are built now, because a closed project stops the subscription. If the void fails, the subscription is still cancelled and the token is kept, so the void can be retried (phase 4).
- 2026-12-29 (phase 2): the first paid charge also sends the receipt, which doubles as the setup confirmation.
- 2026-12-29 (phase 2): the message wording is a draft in `afif/recurring.py` (ar/en) with one email template, `templates/emails/recurring_donation_notice.html`. It needs client approval before go-live.

## Verification (phase 1)

- Python: tests written in `afif/tests/test_dibsy.py` and `recurring_donation/test_recurring_donation.py`. **They have not run** (no bench in the development container). To run them: `bench --site afif.akwad.qa run-tests --module afif.tests.test_dibsy` and `--module afif.afif.doctype.recurring_donation.test_recurring_donation`. `ruff check` (pyflakes and bugbear rules) is clean on the changed files.
- Frontend: `vitest run` passes (11 files, 102 tests). `vite build` passes in a copy laid out like a bench. Biome is clean on the new files; the existing files already had Biome errors before this work (141 in `frontend/`), and `yarn lint` (`--write`) wasn't run, so that it doesn't reformat them.
- The dialog was checked in a browser against mocked APIs and a stub Dibsy.JS, in Arabic and English: the form validates, and it sends `frequency`, `card_token`, `consent` and `consent_text`.
- Bench tests and the manual test cases on the Dibsy test environment: on hold until the DevC dev environment is set up.

## Verification (phase 2)

- Python: tests written in `afif/tests/test_recurring.py` (scheduler, reminders, receipts), `recurring_donation/test_recurring_donation.py` (due dates, next date, language, stop) and `afif/tests/test_dibsy.py` (token void). **They have not run** (no bench in the development container). To run them: `bench --site afif.akwad.qa run-tests --module afif.tests.test_recurring`, and the two modules listed for phase 1.
- The due-date functions were checked outside Frappe with a stub: the cases in the tests, plus 5,000 random anchors, cycles and days compared against a brute-force search. The message texts and the email template were rendered with Jinja for both languages and all three messages.
- `ruff check` (pyflakes, pycodestyle and bugbear rules, line length 110) and `ruff format --check` (tabs) are clean on the lines changed in this phase. The remaining findings in `donation_api.py` and `hooks.py` are in code this phase didn't touch.
- Frontend: one line in `DonationDialog.vue` (sends `lang`). `vitest run` passes (102 tests). Biome reports the same 2 errors in that file as before the change. `vite build` wasn't run for this change.
- Not verified: bench tests, the cron on a real scheduler, email and SMS delivery (whether an outgoing Email Account and the SMS gateway are set up on the dev and production sites isn't known; checked at the end of all phases), and the manual case on the Dibsy test environment.

## Open issues

- The Dibsy test environment (on-demand enabled, keys) is needed to close each phase.
- Email and SMS sending channels on the dev and production sites: to be checked at the end of all phases.
- Remaining questions for Dibsy and the client are tracked in the task comments, outside this repository.
