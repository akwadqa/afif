# Phase 4: Cancellation and donor self-service

## Goal

Admins and donors can cancel a subscription. A cancelled subscription can never be charged again, because its card token is voided at Dibsy.

## Scope

- Admin: a **Cancel** button on `Recurring Donation`, with a reason.
- Donor: a signed link (random `manage_token`) sent by SMS/email in the setup message, reminders and receipts.
  - Guest endpoints `get_recurring(manage_token)` and `cancel_recurring(manage_token, reason)`, rate limited and returning through `gen_response`. They never return the token, the customer id or other donors' data.
  - Frontend page `/recurring/<token>`: shows the project, amount, cycle, next charge date and card label, with a Cancel button. Bilingual and RTL. **Cancel only:** changing the amount, cycle or card means subscribing again.
  - **Complete payment** (added in phase 3): when a charge needs 3-D Secure again (step-up), the page offers a button that starts a new charge while the donor is there and redirects to the Dibsy checkout. The Dibsy link sent in phase 3 expires after 15 minutes; the step-up message then points to this page instead. Guest endpoint `pay_recurring(manage_token)`, with the same guards as the scheduler (one Pending charge, at most one attempt a day).
- On cancel: `void_card_token()` (`DELETE /v2/customers/{id}/card-tokens/{tokenId}`), then status `Cancelled`, `cancelled_at`, `cancel_reason`, and clear `card_token`. If the void call fails, the subscription is still cancelled locally, and the void is retried and logged. The Dibsy customer is kept for its history.
- Donation Report: filter by `recurring_donation` / `sequence_type`.

## Decisions (2026-12-29)

- **Dibsy Settings:** the public key for Dibsy.JS is the existing `test_api_key` / `production_api_key` (the client confirmed the integration has its test value there). The `test_public_key` / `production_public_key` fields added in phase 1 are removed.
- **Cancel** (admin or donor) reuses phase 2's `stop()`: the token is voided, the status becomes `Cancelled` with `cancelled_at` and `cancel_reason`, the `card_token` column is cleared, and the donor gets a "cancelled" confirmation (email + SMS). Cancelling twice changes nothing. `Pending Setup` and `Active` can be cancelled; `Failed` and `Cancelled` are already ended. Admins aren't alerted when a donor cancels.
- **Admin cancel** asks for a reason (required). **Donor cancel** takes an optional reason, stored as "Cancelled by donor: …".
- **Void retries:** the daily jobs retry the void for `Cancelled` / `Failed` subscriptions whose token is still stored, and log each failure.
- **Guest endpoints** return through `gen_response` (payload in `data`). The page reads them with a small `fetch` helper, because frappe-ui resources read `message`. An unknown token gets the same 404 as any other miss, and no response has the token, the customer id, the donor's contact details or the consent IP.
- **Complete payment:** offered when the subscription is `Active`, `failed_attempts > 0` and no charge is Pending. The donor is there, so the scheduler's "one attempt a day" rule doesn't apply; instead the endpoint is rate limited (5 an hour per IP) and allows at most 3 donor-started attempts a day per subscription. The project is checked as in the scheduler. After 3-D Secure the donor lands on the existing success page.
- **Step-up message:** keeps the Dibsy link (valid 15 minutes, while the charge is Pending) and adds "if the link has expired, complete the payment from your page", with the manage link.
- **Playwright:** `@playwright/test` is added as a frontend dev dependency. The e2e runs against the built SPA with mocked API routes, so it runs without a bench. A run against a real site comes with the DevC environment.

## Files

- `afif/donation_api.py`, `afif/dibsy.py`, `afif/recurring.py`, `afif/hooks.py` (website route)
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/report/donation_report/*`
- `frontend/src/pages/RecurringDonation.vue` (new), `frontend/src/utils/recurringApi.js` (new), `frontend/src/router.js`, `frontend/src/locales/translations.js`
- `frontend/e2e/` and `frontend/playwright.config.js` (new), `frontend/package.json`
- `afif/afif/doctype/dibsy_settings/*` (public key fields removed)

## Tests

- Cancelling calls the void endpoint with the right customer and token. Cancelling twice is harmless.
- A cancelled subscription is skipped by the scheduler.
- An invalid token is refused, and the response leaks nothing.
- Playwright e2e: open the manage link, cancel, and see the cancelled state.

## Done when

The tests and e2e pass, the frontend builds, and on the test environment a donor cancels from the link and no later charge happens.
