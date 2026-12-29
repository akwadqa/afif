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

## Files

- `afif/donation_api.py`, `afif/dibsy.py`, `afif/recurring.py`, `afif/hooks.py` (website route)
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/report/donation_report/*`
- `frontend/src/pages/` (new manage page), `frontend/src/router.js`, `frontend/src/locales/translations.js`

## Tests

- Cancelling calls the void endpoint with the right customer and token. Cancelling twice is harmless.
- A cancelled subscription is skipped by the scheduler.
- An invalid token is refused, and the response leaks nothing.
- Playwright e2e: open the manage link, cancel, and see the cancelled state.

## Done when

The tests and e2e pass, the frontend builds, and on the test environment a donor cancels from the link and no later charge happens.
