# Phase 4: Cancellation and donor self-service

Needs answers to D6, P3 and P4.

## Goal

Admin and donors can stop a subscription. A cancelled subscription is never charged again, and its card token is revoked at Dibsy when the API allows it.

## Scope

- Admin: **Cancel**, **Pause** and **Resume** buttons on `Recurring Donation`. Resume recalculates `next_charge_date` and does not back-charge missed cycles.
- Donor (P3: signed link by default): each subscription has a random `manage_token`, sent in the setup and receipt messages.
  - Guest endpoints `get_recurring(manage_token)` and `cancel_recurring(manage_token, reason)`, both rate limited, returning through `gen_response`. They never return the card token, the customer ID or other donors' data.
  - Frontend page `/recurring/<token>`: shows the project, amount, cycle, next charge date and card label, and has a Cancel button. Bilingual and RTL.
- On cancel: status `Cancelled`, `cancelled_at`, `cancel_reason`. Call `revoke_card_token()` if Dibsy supports it (D6). Otherwise clear `card_token` locally.
- Change amount / cycle / card, only if P4 asks for it.
- Donation Report: filter by `recurring_donation` / `sequence_type`.

## Files

- `afif/donation_api.py`, `afif/dibsy.py`, `afif/recurring.py`, `afif/hooks.py` (website route)
- `afif/afif/doctype/recurring_donation/*`
- `afif/afif/report/donation_report/*`
- `frontend/src/pages/` (new manage page), `frontend/src/router`, `frontend/src/locales/translations.js`

## Tests

- A cancelled or paused subscription is skipped by the scheduler.
- An invalid or reused token is refused, and the response leaks nothing.
- Cancelling twice is harmless.
- Playwright e2e: open the manage link, cancel, and see the cancelled state.

## Done when

The tests and e2e pass, the frontend builds, and on the sandbox a donor cancels from the link and no further charge is made.
