# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 0. Payment status sync fixes | moved to branch `fix/dibsy-status-sync` (`spec/dibsy_status_sync`) | |
| 1. Tracer bullet (manual charge) | in progress: code done, waiting for bench tests and the Dibsy sandbox | `1723a1e`, `d3fb0fa`, `c115dc0`, `0d6af62`, `c431f8a`, `88f703e`, `4af36af`, `b101112`, `1bbd902` |
| 2. Scheduling, cycles and reminders | in progress: code done, waiting for bench tests, the Dibsy sandbox and the sending channels | `2b294fc`, `279174e`, `3cc2600`, `fd6e084`, `463a796`, `b0ce15d`, `6b05361`, `96caa9b`, `a57d249` |
| 3. Failed payments, retries and card expiry | in progress: code done, waiting for bench tests, the Dibsy sandbox and the sending channels | `3c35ba9`, `5cdc69f`, `10f1b4b`, `0ed8a09`, `ae7bdfa`, `ee47ecb` |
| 4. Cancellation and self-service | in progress: code done, waiting for bench tests, the Dibsy sandbox and the sending channels | `a6770f1`, `24def9e`, `a74c3bc`, `e23a614`, `807cc7a`, `73c95f1`, `610aabc`, `9539907`, `a7adfa2`, `1efb30c` |
| 5. Card entry on Dibsy's page only | on hold: the check showed Dibsy's page doesn't save the card, so the Dibsy.JS fields stay for now | |
| Review fixes (PR #18) | in progress: code done, waiting for bench tests | `9d4785f`, `1632bd7`, `bff4059`, `a43b8cc`, `86fb416`, `e2a04dd`, `991650f`, `92edc1d`, `767e952`, `7d6e609`, `afbea87`, `b1950d1`, `b1c7363`, `ec4fd6f`, `c081b68`, `df57bd4`, `6074cd9`, `fc832f5`, `3bfbf13`, `b0f8ba2`, `8e5ce5a`, `895725b`, `0e9c701`, `e844b99` |

## Deviations

- 2026-12-29: phase 1's done criterion "`yarn lint` passes" changed to "Biome reports no new errors", because the frontend already had Biome errors before this work (141 in `frontend/`).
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
- 2026-12-29 (phase 3): decisions recorded in [phase-3-failed-payments.md](phase-3-failed-payments.md#decisions-2026-12-29). The existing flows are kept: one-off donations, the first charge (no retries, stays `Pending Setup`), the webhook, reconciliation and the phase 2 schedule. The new rules apply only to `Active` subscriptions.
- 2026-12-29 (phase 3): new fields not in the original data model: `Donation.failure_code`, `Recurring Donation.expiry_warned_for`, and `recurring_alert_role` in Dibsy Settings (replaces the planned `recurring_failure_notify`).
- 2026-12-29 (phase 3): the phase 2 rule "a failed scheduled charge keeps its date" is replaced by the retry dates (1 day, then 3).
- 2026-12-29 (phase 3): Dibsy step-up payments expire after 15 minutes (On-demand card payments page). The link is still sent, and its expiry counts as one attempt. A "Complete payment" button on the manage page was added to phase 4, so the donor gets a link that doesn't expire.
- 2026-12-29 (phase 3): **Charge now** also sends a step-up link to the donor (before, only the admin saw it).
- 2026-12-29 (phase 3): `translations.js` isn't changed: the failure messages are backend email/SMS texts (ar/en) in `afif/recurring.py`, like phase 2. Draft wording, to be approved by the client.
- 2026-12-29 (phase 3): when a webhook makes a subscription `Failed`, the token void (an HTTP call to Dibsy) runs while that webhook is handled. A failed void is logged and the token is kept, as in phase 2's stop.
- 2026-12-29 (phase 4): decisions recorded in [phase-4-cancellation.md](phase-4-cancellation.md#decisions-2026-12-29).
- 2026-12-29 (phase 4): the Dibsy Settings fields `test_public_key` / `production_public_key` (added in phase 1) are removed. Dibsy.JS now uses `test_api_key` / `production_api_key`, which hold the integration's values. The values stored for the removed fields are left in `__Auth` and are no longer read.
- 2026-12-29 (phase 4): the manage page has its own layout (nav bar and footer, no donation dialog) instead of `DefaultLayout`, because that layout loads Google Analytics, which would get the donor's token in the URL.
- 2026-12-29 (phase 4): the page shows the site language the donor picked, not the subscription's `language`; the project title comes back in that language. A `Failed` subscription shows a "Donate again" link to `/donate`.
- 2026-12-29 (phase 4): Donation Report: `Weekly` added to the frequency filter (`Daily` kept last, for older donations). The Donation list's report shortcut forwards the two new filters.
- 2026-12-29 (phase 4): `vite.config.js` excludes `e2e/` from vitest. The e2e serves the built SPA with a small Node server (`e2e/serve.mjs`) that mimics Frappe's `/assets/afif/frontend` paths, so it runs without a bench. Build into a bench-like copy and pass its folder as `E2E_DIST`, so the tracked `afif/public/frontend` isn't overwritten.
- 2026-12-29 (review of PR #18): the phase 1 deviation on timeouts is replaced. The webhook now finds a charge whose payment id was never received by `metadata.donation`, so it fetches unknown payments from Dibsy too, and acknowledges them only on a `404`. A `408` counts as a timeout, not as a refusal. Charges still without a payment id after an hour are emailed to the alert role every day (`alert_unconfirmed_charges`), and **Link Dibsy payment** on the Donation settles one by its payment id.
- 2026-12-29 (review of PR #18): reconciling these charges from `GET /customers/{id}/payments` was left out, because the shape of that answer isn't in our notes.
- 2026-12-29 (review of PR #18): errors of our side (`api_error`, the new `account_error`, `ip_not_permitted`) no longer count against the donor or message them, and the daily run stops when the Dibsy account or settings are at fault. This replaces the phase 3 rule for `api_error`.
- 2026-12-29 (review of PR #18): a subscription is locked and its end saved first; the token is then voided by a job (`void_ended_token`). This replaces the phase 3 note on voiding while a webhook is handled. The lock is also held while Dibsy answers a charge, so a cancellation either stops the charge or sees its result.
- 2026-12-29 (review of PR #18): `amount`, `frequency` and `donation_project` can't be changed after signup (`set_only_once`).
- 2026-12-29 (review of PR #18): only a key starting with `pk_` is sent to visitors as the public key.
- 2026-12-29 (review of PR #18): sign-ups still in `Pending Setup` after 24 hours, with no payment in progress, are cancelled by a daily job without a message.
- 2026-12-29 (review of PR #18): new message kind `final_receipt`, for a payment already in progress when the donation ended, and new wording for `card_expiring`. Drafts, to be approved by the client with the others.
- 2026-12-29 (review of PR #18): a **Charge now** that fails before the due date keeps the schedule. It used to be retried the next day, and the donor was then charged again on the due date.
- 2026-12-29 (review of PR #18): confirmed that a subscription whose amount is more than the project still needs is cancelled, as in phase 2. The donor now gets a message of its own (`stopped_amount`), because the project is still open. Draft, to be approved by the client with the others.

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

## Verification (phase 3)

- Python: tests written in `recurring_donation/test_recurring_donation.py` (`TestFailedCharges`: retry dates, reset, `Failed`, permanent codes, `ip_not_permitted`, late and repeated results, settings), `afif/tests/test_recurring.py` (`TestFailureNotices`, `TestExpiryWarnings`) and `afif/tests/test_dibsy.py` (`failure_code`). The phase 2 test that expected a failed charge to keep its date was replaced. **They have not run** (no bench in the development container).
- All the donor messages (8 kinds, ar and en, including the failure texts by code) were rendered with Jinja and a stubbed `frappe`. The card expiry parsing was checked for `MM/YY`, leap Februaries and bad values. The Desk list indicator was evaluated with Node for the Retrying, Failed and Active cases.
- `ruff check` (pyflakes, pycodestyle, bugbear) and `ruff format --check` (tabs, line length 110) are clean on the changed Python files. Biome is clean on the new `recurring_donation_list.js`.
- Not verified: bench tests, email and SMS delivery and the admin alert recipients on a real site (checked at the end of all phases), and card `2223 0000 0000 0007` on the Dibsy test environment.

## Verification (phase 4)

- Python: tests written in `recurring_donation/test_recurring_donation.py` (`TestCancel`: void and confirmation, cancelling twice, `Pending Setup`, reason and role required, skipped by the scheduler) and `afif/tests/test_recurring.py` (`TestRetryTokenVoids`, `TestManageEndpoints`, `TestPayFromManagePage`, `TestDonationReportFilters`). The Dibsy test fixture in `afif/tests/test_dibsy.py` now stores the public key in `test_api_key`, which the existing recurring-config test reads. **They have not run** (no bench in the development container).
- The donor messages with the new "cancelled" kind and the step-up text with the manage link were rendered with Jinja and a stubbed `frappe`, in ar and en.
- `ruff check` (pyflakes, pycodestyle, bugbear, line length 110) and `ruff format --check` (tabs) find nothing in the lines this phase changed. The remaining findings (long lines in `get_columns` of `donation_report.py`, `donation_api.py` lines 56 and 154, `hooks.py`) are in code this phase didn't touch.
- Frontend: `vitest run` passes (12 files, 108 tests, including 6 for `recurringApi.js`). `vite build` passes in a bench-like copy. Biome is clean on the new files; `router.js`, `translations.js`, `vite.config.js`, `donation_report.js` and `donation_list.js` report the same errors as before the change.
- Playwright (`yarn e2e`, Chromium, against the built SPA with mocked API routes): 6 tests pass: view and cancel with a reason, keep without a request, unknown link, "Complete payment" redirects to the payment URL, a refused payment shows the error and the new state, Arabic RTL by default. The page was also checked by screenshot in Arabic and English.
- Not verified: bench tests, the endpoints and the `/recurring/<token>` route on a real site (needs `bench restart` and `yarn build`), the token void on the Dibsy test environment, and email and SMS delivery (checked at the end of all phases).

## Verification (review fixes)

- The repo's test files for `dibsy`, `recurring` and `Recurring Donation` were run with the real controllers on an in-memory stand-in for Frappe, **not on a bench**: 150 of 151 pass. The other one (`test_filters_by_recurring_donation_and_sequence_type`) needs a real database. Each fix was reverted, and its tests failed. Five mistakes in the older tests were corrected.
- The stand-in can't show how the row locks behave between two real requests, nor the query of `retry_token_voids`.
- Frontend: `vitest run` passes (13 files, 111 tests), with the real `DonationDialog.vue` mounted for the closed-dialog fix. `vite build` and the Playwright tests weren't run for these changes.
- Not verified: that Dibsy returns `metadata` when a payment is fetched, which finding a lost charge depends on; that its public keys start with `pk_`; the Desk button.

## Open issues

- **Card entry, kept on 2026-12-29:** the recurring signup shows card fields in our dialog. Dibsy's own page doesn't save the card for later charges (checked on 2026-12-29, see phase 5), so they stay for now. Still to ask Dibsy whether a hosted option exists or is planned. Meanwhile, the card fields sit in a "Secure payment by Dibsy" box that says Afif never sees or stores the card.
- To approve: the `commit()` calls around Dibsy requests. Without the one before a charge, a timeout would roll back the Donation and the next run would charge again.
- The Dibsy test environment (on-demand enabled, keys) is needed to close each phase.
- Email and SMS sending channels on the dev and production sites: to be checked at the end of all phases.
- For Dibsy (task comments): is a webhook sent when an `open` payment expires, and do `expired` / `cancelled` payments carry `details.failureReason`? The code doesn't depend on the answers.
- Remaining questions for Dibsy and the client are tracked in the task comments, outside this repository.
