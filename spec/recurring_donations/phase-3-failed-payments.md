# Phase 3: Failed payments and retries

The task marks this part "to be reviewed". It needs answers to D5, D7, D9 and P10.

## Goal

A failed recurring charge is retried on a fixed schedule. After too many failures, the subscription stops and both the donor and the admin know why.

## Scope

- Webhook on a failed `recurring` Donation: increase `failed_attempts`, store `last_failure_reason`, and set `next_charge_date = today + retry delay` (from `retry_after_days`).
- Permanent failures (expired or stolen card, per D7) skip the retries and set the subscription to `Failed` at once.
- After `max_failed_attempts`, the subscription becomes `Failed`.
- A success resets `failed_attempts` and resumes the normal cycle.
- Issuer asks for authentication on a recurring charge (D5): treat it as a failure, and send the donor a link to a new `first` payment to renew the card.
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

## Done when

The tests pass, and a sandbox run with a test card that declines shows the retry and then the `Failed` state, with the notifications sent.
