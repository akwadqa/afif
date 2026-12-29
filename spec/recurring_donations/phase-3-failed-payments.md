# Phase 3: Failed payments, retries and card expiry

## Goal

A failed recurring charge is retried or stopped according to its failure code. A step-up 3-D Secure request reaches the donor. Expiring cards are caught before they fail.

## Scope

- On a failed recurring charge (from the create response or the webhook), store `last_failure_reason` (code + message), then:
  - Temporary (`insufficient_funds`, `card_declined`, `refused_by_issuer`, `unknown_reason`): `failed_attempts += 1`, next try after 1 day, then 3 days. After 3 failed attempts, the subscription is `Failed`.
  - Permanent (`card_expired`, `invalid_card_number`, `possible_fraud`, `invalid_cvv`): `Failed` at once.
  - `ip_not_permitted`: retry, and alert admin (it is about our server).
  - A success resets `failed_attempts` and resumes the normal cycle.
- Step-up (`open` with a checkout link): send the link to the donor by SMS/email. If it ends `expired` or `failed` (`authentication_failed`), it counts as a failed attempt.
- Card expiry: when `card_expiry` or `token_expires_at` is before `next_charge_date`, warn the donor once that the subscription will stop, and invite them to subscribe again with a new card.
- Notifications: to the donor on a failed charge and when the subscription fails (localized by failure code, because Dibsy's `failureMessage` is English only); to the internal recipient (to be decided) when a subscription fails.
- Desk: a list filter / indicator for `Failed` subscriptions.

## Files

- `afif/dibsy.py`, `afif/recurring.py`
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- Notification templates, `frontend/src/locales/translations.js` (failure messages)

## Tests

- Temporary failures follow the retry dates, and a later success resets the counter. 3 failures → `Failed`.
- A permanent code → `Failed` at once.
- A step-up link is sent, and its expiry counts as one failed attempt.
- A late webhook for an older charge doesn't overwrite a newer state.
- The expiry warning is sent once.

## Done when

The tests pass. On the test environment, card `2223 0000 0000 0007` shows the retries and then `Failed`, with the notifications sent.
