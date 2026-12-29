# Recurring donations (Dibsy)

## Requirement

A donor can choose a recurring donation (weekly, monthly or annual) on any project. They enter their card once, and later payments are charged automatically through Dibsy's payment API, with no action from the donor.

The task asks for:

- Recurring payments using `sequenceType: recurring`.
- Customer identification (`customerId`) and saved card tokens (`cardToken`).
- Configurable payment cycles, within what the API supports.
- Payment status updates through webhooks.
- Handling of failed payments and subscription cancellation.
- **Confirm whether Dibsy schedules subscriptions itself, or whether our backend must schedule the charges.**

Reference: https://dibsy.dev/payments

## Answer: who schedules?

**Our backend.** Dibsy's "How payments work" page, for recurring payments with a card token:

> The customer completes 3-D Secure once, on the first payment. After that your server charges the same card token whenever it needs to.

Every later payment in that flow is a call from our server. There is no subscription resource, interval or schedule field anywhere in the API. `sequenceType: recurring` is only a flag on one payment that we create. Dibsy also recommends that the merchant "retry failed charges" from webhooks. Scheduling, retries and cancellation all live in our backend.

## What the Dibsy docs confirm

Source: the dibsy.dev pages Payments, Customers, Card tokens, How payments work, On-demand card payments, Dibsy.JS, Webhooks, Status changes and Errors (pasted on 2026-12-29). Base URL `https://api.dibsy.one/v2`, `Authorization: Bearer {secret_key}`.

| Topic | Documented behavior |
|---|---|
| Payment `sequenceType` | `oneoff` (default) or `recurring`. There is no `first` value. |
| Recurring charge | `POST /v2/payments` with `sequenceType: recurring`, `method: creditcard`, `customerId` (required) and `cardToken` (required for `creditcard`) |
| Required payment fields | `amount {currency, value}`, `description`, `redirectUrl`, `method` |
| Methods for recurring | **Cards only.** Apple Pay and Google Pay need a fresh `applePayToken` / `googlePayToken` on every payment, and NAPS has no token. |
| Customers | `POST /v2/customers` (`name` and `email` **required**; `phone` and `metadata` optional), `GET` / `DELETE /v2/customers/{id}`, `GET /v2/customers/{id}/payments` |
| Dibsy.JS | Script `https://cdn.dibsy.one/js/dibsy-2.0.0.js`. `await Dibsy('{public_key}', { locale: 'en_US' })`, then `createComponent` for `cardHolder`, `cardNumber`, `expiryDate` and `verificationCode`, each mounted into a div. `await dibsy.cardToken()` returns `{ token, error }`. The fields are Dibsy iframes. A CSP must allow `cdn.dibsy.one`. |
| New card token | Valid **15 minutes** until it is used in the first payment |
| First payment with a token | Returns `status: "open"` and `_links.checkout.href`. The donor completes 3-D Secure, which **validates the token**. After `succeeded`, the token can be charged on demand. |
| Later (on-demand) payments | The create response has `status: "succeeded"` or `"failed"` (direct capture), or `"open"` with a checkout link (step-up 3-D Secure). "Always branch on `status` after every charge." |
| Card tokens | `GET /v2/customers/{id}/card-tokens` → `cardTokens[]` with `id` (`tk_…`), `cardBin`, `cardLast4`, `cardHolder`, `cardScheme`, `expiry` (`MM/YY`), `expiresAt` (token expiry). `DELETE /v2/customers/{id}/card-tokens/{tokenId}` → `204`, which "immediately prevents any further recurring charges". |
| Account | On-demand payments must be **enabled by Dibsy Customer Success**. |
| Consent | "Only charge on demand when the customer has given **recorded consent**. Notify them **before and after each charge**." |
| Webhooks | Set per payment with `webhookUrl`; only payments and payment links send them. The body is `{ "resource": "payment", "id": "pt_…" }`, and the receiver re-fetches the payment. Any `2xx` acknowledges it. Anything else (4xx, 5xx, timeout) is **retried 9 times over about 8 h 31 min**, after which the webhook is marked dead. Dibsy asks for a fast acknowledgement, with heavy work done in the background. |
| Payment statuses | `open` (waiting), `authorized` (funds held), `succeeded` (paid), `failed`, `cancelled`, `expired` (not paid in time), `on hold` (under review by Dibsy), `refunded`, `partially refunded`, `settled` (**funds paid out to our bank**, which comes after `succeeded`) |
| Failure reasons | `details.failureReason` + `details.failureMessage` (the message is customer-ready, in English). Codes: `unknown_reason`, `naps_card_not_permitted`, `invalid_cvv`, `ip_not_permitted`, `refused_by_issuer`, `insufficient_funds`, `card_expired`, `invalid_card_number`, `possible_fraud`, `card_declined` (withdrawal limit), `authentication_failed` |
| API errors | JSON `{status, title, details, fieldName}`; `fieldName` only on `422` |
| Refunds | `POST /v2/payments/{id}/refunds` (out of scope here) |
| Test cards | `4242 4242 4242 4242` and `5123 4500 0000 0008` succeed; `2223 0000 0000 0007` fails with insufficient funds |

## Target flow

1. **Dialog.** The donor picks Weekly, Monthly or Annual on any project, and gives a name and an email (Dibsy requires them). They tick a consent checkbox and enter the card in a **Dibsy.JS form**. `dibsy.cardToken()` returns a `cardToken`, which the browser sends to `create_donation` at once.
2. **Setup.** The backend creates a `Recurring Donation` (`Pending Setup`) and a Dibsy customer (`POST /v2/customers`). It then makes the first charge: `POST /v2/payments` with `sequenceType: recurring`, `method: creditcard`, `cardToken` and `customerId` → `open` + checkout URL. The donor is redirected to complete 3-D Secure while still in the browser.
3. **First charge result.** On `succeeded`, the token is validated and the subscription becomes `Active`. If the donor abandons 3-D Secure, or the payment fails or expires, **the subscription never becomes Active and is never charged**. The donor simply tries again.
4. **Later charges.** The daily scheduler charges due subscriptions with the same token and branches on the response status:
   - `succeeded`: move `next_charge_date` forward one cycle.
   - `failed`: retry policy.
   - `open` (step-up): the bank asks for 3-D Secure again, and the donor isn't present. We send them the checkout link by SMS/email, and the charge stays pending until it is completed or expires.
5. **Webhook.** Confirms each status (re-fetch, as today).
6. **Cancel.** Void the token (`DELETE …/card-tokens/{tokenId}`) and set the subscription to `Cancelled`.

## Current state of the code

- The recurrence UI exists in `DonationDialog.vue` (Monthly / Annual / Daily), but **it is commented out** (`<!-- Recurrence: hidden for now -->`), so donors don't see it on the live site. `create_donation()` has no frequency argument. `Donation.donation_frequency` exists (`One-Time / Daily / Monthly / Annual`), but it is always `One-Time`.
- `afif/dibsy.py` creates one-off hosted-checkout payments without `method`, so the donor picks any method enabled on the account (card, NAPS, Apple Pay, Google Pay) on Dibsy's page. One-off donations keep doing that.
- The webhook re-fetches the payment, finds the Donation by `gateway_transaction_id`, and never changes a `Paid` donation.
- `hooks.py` has a `scheduler_events.daily` entry.

### Gaps in the current `dibsy.py`

These affect one-off donations today. Recurring donations depend on them being fixed.

1. **The webhook always answers `200 OK`, even when processing fails** (the `except` branch returns `"OK"`). If `GET /payments/{id}` errors out, or the save fails, Dibsy sees success and **never retries**, so the donation stays `Pending` for good. Dibsy would retry for about 8.5 hours if we returned an error.
2. **Nothing re-checks Pending donations.** A missed or failed webhook is never caught up. Dibsy says that after its last retry "you then need to fetch the latest state from the API".
3. **`settled` is not in `STATUS_MAP`,** so it maps to `Pending`. `settled` means the money was paid out, which comes after `succeeded`. In the normal flow the `succeeded` webhook has already marked the donation `Paid`, and `settled` is ignored. But if `succeeded` was missed (gap 1), the next webhook we process says `settled`, and the donation stays `Pending` although it was paid. `on hold` (under review) also maps to `Pending`, which is correct.
4. **`failure_reason` holds the status instead of the reason.** The code reads `payment.failureReason`, but Dibsy puts it in `details.failureReason` / `details.failureMessage`. This affects only what admins read on the Donation, not its status.
5. **`method` is documented as required but not sent.** One-off checkouts work without it, so the API accepts it in practice. To confirm which API version we call, check `Dibsy Settings → test/production API base URL` on the site (it should be `https://api.dibsy.one/v2`). Recurring charges always send `method: creditcard`, so they don't depend on this.

**Likely causes of the Pending donations in production** (not verified; we have no production access): the donor left the hosted checkout without paying (`open` → `expired`), with that last webhook missed or failed; gaps 1 and 3; or a payment `on hold`. A read-only check that re-fetches each Pending donation from Dibsy would show the real cause. Gaps 1 to 3 are fixed by the reconciliation in phase 0.

## Decisions

### Agreed with the product owner (2026-12-29)

- **Cycles:** `Weekly / Monthly / Annual` (`Daily` is dropped).
- **All projects** can take recurring donations.
- **Runs until cancelled** (no end date or number of payments).
- **Project closed or target reached:** the subscription is **stopped**. No more charges, the token is voided, status becomes `Cancelled` with reason "Project closed", and the donor is notified.
- **Retries:** after 1 day, then 3 days. After 3 failed attempts in a row, the subscription becomes `Failed`.
- **Pre-charge reminder:** 3 days before monthly and annual charges, 1 day before weekly ones. A receipt is sent after each charge.
- **Donor self-service** through a signed link sent by SMS or email (no account).
- **Donors can only cancel.** Changing the amount, cycle or card means cancelling and subscribing again.

### Proposed, approved by the product owner (2026-12-29)

- **Charge day (P6):** anchor on the first charge date, and compute each due date from the anchor so it doesn't drift.
  - Monthly: the same day each month. For the 29th to 31st, use the last day of shorter months (Jan 31 → Feb 28 → Mar 31).
  - Weekly: the same weekday.
  - Annual: the same date. Feb 29 becomes Feb 28 in non-leap years.
- **Cards only for recurring**, because that is what the API supports. NAPS, Apple Pay and Google Pay stay available for one-off donations.
- **Our own card form (Dibsy.JS)** for recurring donations only. One-off donations keep the hosted checkout. **Withdrawn on 2026-12-29:** card details are to be entered on Dibsy's page only, see [phase 5](phase-5-dibsy-card-page.md).
- **Recorded consent:** a required checkbox. `consent_at`, `consent_ip` and `consent_text` are stored on the subscription.
- **One Donation per charge,** linked to the `Recurring Donation`. Totals, the Donation Report and the target cap stay unchanged.
- **Stored card data:** only the token id (`Password` field) and its display metadata. Never a card number. The token id is never returned by a guest API.
- **One Dibsy customer per subscription.**
- **No double charge:** a row lock, and at most one `Pending` charge per subscription.
- **Failure handling by code:**
  - Retry (temporary): `insufficient_funds`, `card_declined`, `refused_by_issuer`, `unknown_reason`.
  - Stop at once and ask the donor to subscribe again (permanent): `card_expired`, `invalid_card_number`, `possible_fraud`, `invalid_cvv`.
  - `authentication_failed` on a step-up counts as a failed attempt.
  - `ip_not_permitted` is about our server, not the donor: retry, and alert admin.
  - Donor messages are translated by code (Arabic and English), because `failureMessage` is English only.
- **Card renewal (Dibsy question D9) is deferred.** This is safe: if a renewed card breaks the token, the charge fails, which is handled by the retry and stop rules above, and the donor is notified. No money is at risk, only a missed donation. Before a charge, we also warn the donor when the card `expiry` or the token `expiresAt` is before the next charge date.

## Data model

### New DocType: `Recurring Donation`

| Field | Type | Notes |
|---|---|---|
| `donation_project` | Link → Donation Project | reqd |
| `donation_program` | Link → Donation Program | fetched from the project |
| `amount` | Currency | reqd, per charge |
| `currency` | Data | from Dibsy Settings |
| `frequency` | Select `Weekly / Monthly / Annual` | reqd |
| `status` | Select `Pending Setup / Active / Failed / Cancelled`, read-only | |
| `donor_name`, `donor_mobile`, `donor_email`, `is_anonymous` | as in Donation | `donor_name` and `donor_email` are reqd |
| `language` | Select `ar / en`, read-only | language of the donor messages, from the dialog at signup (added in phase 2) |
| `dibsy_customer_id` | Data, read-only | `ct_…` |
| `card_token` | Password, read-only | `tk_…`, never exposed |
| `card_scheme`, `card_last4`, `card_expiry` | Data, read-only | shown as "VISA •••• 4242", `MM/YY` |
| `token_expires_at` | Date, read-only | |
| `start_date` | Date, read-only | first successful charge; the anchor for due dates |
| `next_charge_date` | Date, read-only, indexed | |
| `last_charge_date` | Date, read-only | |
| `failed_attempts` | Int, read-only | reset on success |
| `last_failure_reason` | Small Text, read-only | `failureReason` code + message |
| `reminder_sent_for` | Date, read-only | the charge date the reminder was sent for |
| `expiry_warned_for` | Date, read-only | the card or token expiry date the warning was sent for (added in phase 3) |
| `consent_at`, `consent_ip`, `consent_text` | Datetime, Data, Small Text, read-only | |
| `cancelled_at`, `cancel_reason` | Datetime, Small Text | |
| `manage_token` | Data, read-only, unique | random secret for the donor's manage link |

### Changes to `Donation`

| Field | Type | Notes |
|---|---|---|
| `recurring_donation` | Link → Recurring Donation, read-only | empty for one-off donations |
| `sequence_type` | Select `oneoff / recurring`, read-only | as sent to Dibsy |
| `failure_code` | Data, read-only | Dibsy `details.failureReason`, or `api_error` (added in phase 3) |
| `donation_frequency` | existing | options become `One-Time / Weekly / Monthly / Annual` (existing `Daily` / `Annual` values are kept as they are; a patch only if any exist) |

### Changes to `Dibsy Settings`

| Field | Type | Notes |
|---|---|---|
| `enable_recurring` | Check | feature switch |
| `test_api_key`, `production_api_key` (existing) | Password | the Dibsy.JS public key; the `*_public_key` fields added in phase 1 were removed in phase 4 |
| `max_failed_attempts` | Int | default 3 |
| `retry_after_days` | Data | default `1,3` |
| `reminder_days_monthly`, `reminder_days_weekly` | Int | defaults 3 and 1; the monthly value also applies to annual; 0 turns reminders off |
| `recurring_alert_role` | Link → Role | who is emailed internal alerts; System Manager when empty (decided in phase 3) |

## Affected areas

- `afif/dibsy.py`: the gap fixes; `create_customer()`, `charge_recurring()`, `list_card_tokens()`, `void_card_token()`; webhook support for recurring charges.
- New `afif/recurring.py`: scheduling, retries, reminders, expiry warnings and state changes. `afif/hooks.py` gets the scheduler jobs.
- `afif/donation_api.py`: `create_donation()` accepts `frequency`, `card_token` and `consent`; guest endpoints for the public key, and to view or cancel by `manage_token`.
- DocTypes: `recurring_donation` (new), `donation`, `dibsy_settings`.
- Frontend: `DonationDialog.vue` (un-hide and rework the recurrence card, Dibsy.JS form, consent); manage page `/recurring/<token>`; `translations.js`.
- Notifications (SMS / email): setup confirmed, pre-charge reminder, receipt, failed charge, step-up link, card expiring, cancelled.
- Donation Report: filter by `recurring_donation` / `sequence_type`.

## Phases

0. [Phase 0: Payment status sync fixes (existing one-off flow)](phase-0-status-sync.md)
1. [Phase 1: Tracer bullet, one monthly subscription charged manually](phase-1-tracer-bullet.md)
2. [Phase 2: Scheduling, cycles and reminders](phase-2-scheduling.md)
3. [Phase 3: Failed payments, retries and card expiry](phase-3-failed-payments.md)
4. [Phase 4: Cancellation and donor self-service](phase-4-cancellation.md)
5. [Phase 5: Card entry on Dibsy's page only](phase-5-dibsy-card-page.md)

## Testing environment

Development uses mocked Dibsy calls in unit tests, so it doesn't wait for the sandbox. **The Dibsy test environment must be set up before any phase can be closed,** because each phase's manual test cases run against it:

- On-demand payments enabled on the Afif **test** account (Dibsy Customer Success).
- The test keys in `Dibsy Settings`, with environment = Test: `test_api_key` (the Dibsy.JS public key) and `test_secret_key`.
- A webhook URL reachable from Dibsy for the test site.
- Test cards: `4242 4242 4242 4242` (success), `2223 0000 0000 0007` (insufficient funds).

## Go-live prerequisites

- On-demand payments enabled on the **live** account.
- `bench restart` after the Python changes (gunicorn `--preload`), and `migrate` + `clear-cache` after the hooks and DocType changes.
- Consent text and notification wording approved.
- `test_api_key` / `production_api_key` hold the Dibsy **public** key (`pk_...`), and the secret key is only in the secret key fields. With anything else there, recurring donations stay off.
- After `migrate`, check in Dibsy Settings that the reminder days are 3 and 1 (patch `set_recurring_reminder_days`).
- `cdn.dibsy.one` allowed if the site sets a Content Security Policy.

## Open items

Questions still waiting on Dibsy or the client are tracked in the task comments, outside this repository.
