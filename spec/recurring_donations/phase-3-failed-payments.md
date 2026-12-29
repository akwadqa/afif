# Phase 3: Failed payments, retries and card expiry

## Goal

A failed recurring charge is retried or stopped according to its failure code. A step-up 3-D Secure request reaches the donor. Expiring cards are caught before they fail.

## Decisions (2026-12-29)

- **The current behavior is kept.** One-off donations, the first charge (a failed first charge leaves the subscription `Pending Setup`, never retried), the webhook, reconciliation and the phase 2 schedule work as before. The rules below apply only to charges of `Active` subscriptions.
- **Failure code:** a new `failure_code` field on `Donation`, set from `details.failureReason`, so the rules don't parse the `code: message` text. `api_error` when Dibsy refused the charge request (4xx, no payment). Empty when Dibsy gives no code (e.g. `expired`).
- **Rules by code:**
  - Temporary: `insufficient_funds`, `card_declined`, `refused_by_issuer`, `unknown_reason`, `authentication_failed`, an expired or cancelled step-up, and any other or missing code. `failed_attempts += 1`, and the next try is `retry_after_days` after the failure (default `1,3`). When `failed_attempts` reaches `max_failed_attempts` (default 3), the subscription is `Failed`.
  - Permanent: `card_expired`, `invalid_card_number`, `possible_fraud`, `invalid_cvv`. `Failed` at once.
  - Our side, not the donor: `ip_not_permitted`, `account_error` (Dibsy answered 401, 403 or 429) and `api_error` (any other refused request). Retried the next day, **not counted** as an attempt. Admin is alerted and the donor isn't messaged.
  - `ip_not_permitted`, `account_error` and missing Dibsy Settings would fail every other charge too, so the daily run stops there and the rest wait for the next run.
  - A **Charge now** that fails before the due date, while nothing is being retried, isn't counted and keeps `next_charge_date`: the scheduled charge is the next try. A permanent code still means `Failed`.
  - A success resets `failed_attempts`, and the next date comes from the anchor again (phase 2 rule), so retries never move the cycle.
- **`Failed` is final:** the card token is voided (as in phase 2's stop), and the donor is invited to subscribe again.
- **Late or repeated results:** only the subscription's latest charge changes it. A repeated webhook changes nothing, because the Donation status doesn't change.
- **Step-up:** a Dibsy step-up payment expires 15 minutes after it is created (On-demand card payments page, `expiresAt`). The checkout link is sent at once by email and SMS, saying it is valid for 15 minutes. If it ends `expired`, `cancelled` or `failed`, it counts as one temporary failure. Expiry reaches us by webhook, or else through the hourly reconciliation (Pending donations older than 30 minutes). A link that never expires is added in phase 4 ("Complete payment" on the manage page).
- **No pre-charge reminder while retrying** (`failed_attempts > 0`): the failed-charge message already gives the retry date.
- **Card expiry warning:** within 30 days of the next charge (a new subscription is charged at once, so not earlier), when `card_expiry` (valid through the end of its month) or `token_expires_at` is before `next_charge_date`, the donor is warned once. `expiry_warned_for` (new Date field) holds the expiry date the warning was sent for, so a new warning goes out only if the card details change. The charge then fails with `card_expired` and the subscription becomes `Failed`.
- **Internal alerts** go by email to the users of `recurring_alert_role` (new Dibsy Settings field), or System Manager when it is empty: when a subscription becomes `Failed`, on the errors of our side above, and when the daily run stops because of missing settings.
- **Messages** stay in the backend (email + SMS, donor's language, as in phase 2), localized by failure code because Dibsy's `failureMessage` is English only. `translations.js` isn't needed in this phase; the wording is a draft until the client approves it.

## Scope

- `Donation.failure_code`; `dibsy._apply_status` and the `api_error` path set it.
- `RecurringDonation.on_charge_result`: the rules above, the latest-charge guard, and `fail()` (voids the token, `Failed`).
- Dibsy Settings: `max_failed_attempts`, `retry_after_days`, `recurring_alert_role`.
- `afif/recurring.py`: messages (charge failed, subscription failed, step-up link, card expiring), admin alerts, `send_expiry_warnings()` in the daily jobs, no reminder while retrying.
- Desk: list indicators by status (Failed in red), status as a standard filter.

## Files

- `afif/dibsy.py`, `afif/recurring.py`
- `afif/afif/doctype/donation/donation.json`
- `afif/afif/doctype/recurring_donation/*` (new `recurring_donation_list.js`), `afif/afif/doctype/dibsy_settings/*`
- Tests: `afif/tests/test_recurring.py`, `recurring_donation/test_recurring_donation.py`, `afif/tests/test_dibsy.py`

## Tests

- Temporary failures follow the retry dates, and a later success resets the counter and keeps the cycle. 3 failures → `Failed`, token voided.
- A permanent code → `Failed` at once. `ip_not_permitted` isn't counted and alerts admin.
- A step-up link is sent, and its expiry counts as one failed attempt.
- A late result for an older charge, or a repeated webhook, doesn't change the subscription.
- A failed first charge still leaves `Pending Setup`; a one-off failure only gets `failure_code`.
- The expiry warning is sent once. No reminder while retrying.

## Done when

The tests pass. On the test environment, card `2223 0000 0000 0007` shows the retries and then `Failed`, with the notifications sent (the sending channels are checked at the end of all phases).
