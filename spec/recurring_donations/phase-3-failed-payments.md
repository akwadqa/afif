# Phase 3: Failed payments, retries and card expiry

The task marks this part "to be reviewed". It needs answers to D5, D7, D9, D12 and P10.

## Goal

A failed recurring charge is retried on a fixed schedule. After too many failures, the subscription stops and both the donor and the admin know why. Expiring cards are caught before they fail.

## Scope

- Webhook on a failed `recurring` Donation: increase `failed_attempts`, store `last_failure_reason` (from `details.failureReason` / `details.failureMessage`), and set `next_charge_date = today + retry delay` (from `retry_after_days`).
- Permanent failures (expired or stolen card, per D7) skip the retries and set the subscription to `Failed` at once.
- After `max_failed_attempts`, the subscription becomes `Failed`.
- A success resets `failed_attempts` and resumes the normal cycle.
- The bank asks for 3-D Secure again on a later charge (documented, D5): the charge stays pending, and we send the donor Dibsy's checkout URL by email/SMS. If it expires unpaid, it counts as a failed attempt.
- Card expiry: the daily job compares `card_expiry` and `token_expires_at` with `next_charge_date`. About 7 days before, it notifies the donor with a link to save a new card. Saving a new card (Vault, as in phase 1) replaces the token and voids the old one (`DELETE …/card-tokens/{tokenId}`).
- A charge left `open` or `authorized` (D12) is re-checked with `GET /v2/payments/{id}` by the daily job, in case a webhook was missed.
- Notifications (P7, P10): to the donor on a failed charge and when the subscription fails, with a link to update the card or donate again; to admin when the subscription fails.
- A Desk list filter / indicator for `Failed` and `Paused` subscriptions.

## Files

- `afif/dibsy.py` (webhook), `afif/recurring.py`
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- Notification templates (email / SMS)

## Tests

- Temporary failure → retry dates follow the settings, and a later success resets the counter.
- 3 failures → the subscription is `Failed` and is no longer charged.
- A permanent failure code → `Failed` at once.
- A late webhook for an older charge doesn't overwrite a newer state.
- A card expiring before the next charge triggers one notice, not one per day.
- Replacing the card voids the old token.

## Done when

The tests pass, and a sandbox run with a test card that declines shows the retry and then the `Failed` state, with the notifications sent. A test card with a near expiry date gets the expiry notice.
