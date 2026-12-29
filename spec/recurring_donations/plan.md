# Recurring donations (Dibsy)

## Requirement

A donor can choose a recurring donation (monthly, weekly, etc.). They enter their card once, and later payments are charged automatically through Dibsy's payment API, with no action from the donor.

The task asks for:

- Recurring payments using `sequenceType: recurring`.
- Customer identification (`customerId`) and saved card tokens (`cardToken`).
- Configurable payment cycles (monthly, weekly, etc.), within what the API supports.
- Payment status updates through webhooks.
- Handling of failed payments and subscription cancellation (marked "to be reviewed").
- **Confirm whether Dibsy schedules subscriptions itself, or whether our backend must schedule the charges.**

Reference: https://dibsy.dev/payments

## Answer: who schedules?

**Our backend.** Dibsy's "How payments work" page says it plainly, for recurring payments with a card token:

> The customer completes 3-D Secure once, on the first payment. After that your server charges the same card token whenever it needs to.

Every later payment in that flow is a call **from our server** ("Payment with the same token"). The other pages agree: there is no subscription resource and no interval, start date or schedule field, and `sequenceType: recurring` is only a flag on one payment that we create. Dibsy never creates a payment by itself, so the schedule, the retries and the cancellation all live in our backend.

## What the Dibsy docs confirm

Source: the Payments, Customers, Card tokens and "How payments work" pages, pasted on 2026-12-29. Base URL `https://api.dibsy.one/v2`, `Authorization: Bearer {secret_key}`.

| Topic | Documented behavior |
|---|---|
| Payment `sequenceType` | `oneoff` (default) or `recurring`. There is **no** `first` value. |
| Recurring charge | `POST /v2/payments` with `sequenceType: recurring`. `customerId` is required. `cardToken` is required when `method` is `creditcard`. |
| Required payment fields | `amount {currency, value}`, `description`, `redirectUrl`, `method` (`creditcard`, `naps`, `applepay`, `googlepay`) |
| Payment methods for recurring | **Cards only.** Apple Pay and Google Pay need a fresh `applePayToken` / `googlePayToken` on every payment, and NAPS has no token. |
| Payment statuses | `open`, `succeeded`, `failed`, `settled`, `refunded`, `partially refunded`, `authorized`, `cancelled`, `expired` |
| Failure details | `details.failureReason` and `details.failureMessage` (inside `details`, not at the top level) |
| Customers | `POST /v2/customers`: `name` and `email` are **required**, `phone` and `metadata` are optional. `GET` and `DELETE /v2/customers/{id}`. `GET /v2/customers/{id}/payments` lists the customer's payments. |
| Card tokens: create | **In the browser:** our page collects the card with **Dibsy.JS** and sends it to the Vault with our **public key**. The Vault returns a `cardToken`. Card details never reach our server. (Guides: `/dibsy-js`, `/cards`, `/on-demand-payments`.) |
| First payment with a token | Returns a checkout URL. The donor is redirected to complete **3-D Secure once**. |
| Later payments with the token | Our server creates them. The response is either **captured**, or **3-D Secure asked again**. |
| Card tokens: list | `GET /v2/customers/{id}/card-tokens` → `cardTokens[]` with `id` (`tk_…`), `cardBin`, `cardLast4`, `cardHolder`, `cardScheme`, `expiry` (`MM/YY`), `expiresAt` (when the **token** expires) |
| Card tokens: void | `DELETE /v2/customers/{id}/card-tokens/{tokenId}` → `204`, which "immediately prevents any further recurring charges against it" |
| Refunds | `POST /v2/payments/{id}/refunds` (up to `amountRemaining`). Refund statuses are `pending`, `approved`, `rejected`. |
| Hosted checkout | `_links.checkout`, lifetime `expiresAt` (about 15 min). `locale` supports only `en_US`. |

## Target flow

1. **Customer.** `POST /v2/customers` with the donor's name, email and phone, plus `metadata` (subscription id) → `ct_…`.
2. **Save the card.** Our donation dialog shows a **Dibsy.JS card form**. The browser sends the card to the Vault with our public key and gets a `cardToken` (`tk_…`), which it passes to `create_donation`. Afif never sees the card number.
3. **First charge.** `POST /v2/payments` with `sequenceType: recurring`, `customerId` and `cardToken` → a checkout URL. We redirect the donor to complete 3-D Secure, and the webhook confirms the result. The first charge is a `Donation` like any other.
4. **Later charges.** Our daily scheduler sends `POST /v2/payments` with `sequenceType: recurring`, `method: creditcard`, `customerId`, `cardToken`, `webhookUrl`, `redirectUrl` and `metadata` (donation, subscription). The donor is not present: the charge is either captured at once, or the bank asks for **3-D Secure again**. In that case we send the donor the checkout URL by email/SMS, and the charge counts as pending until they complete it or it expires.
5. **Status.** The existing webhook re-fetches `GET /v2/payments/{id}` and updates the Donation. The subscription reacts: on success, move the next charge date forward; on failure, retry.
6. **Card details.** Read from `GET /v2/customers/{id}/card-tokens`: last 4, scheme, card expiry, token expiry.
7. **Cancel.** Void the token (`DELETE …/card-tokens/{tokenId}`), and mark the subscription `Cancelled`.

## Current state of the code

- `Donation.donation_frequency` exists (`One-Time / Daily / Monthly / Annual`, default `One-Time`). There is no `Weekly`.
- `DonationDialog.vue` shows Monthly / Annual / Daily options, but **the chosen value is never sent**. `create_donation()` (`afif/donation_api.py`) has no frequency argument, so every donation is saved as `One-Time`. Donors can believe they set up a recurring donation that does not exist.
- `afif/dibsy.py` only creates one-off checkout payments. The webhook re-fetches the payment, finds the Donation by `gateway_transaction_id`, and never changes a `Paid` donation. This design is kept.
- `hooks.py` already has a `scheduler_events.daily` entry.

### Gaps between `dibsy.py` and the docs

These were found while reading the docs. They affect one-off donations today, and recurring donations depend on them.

1. **`failure_reason` is never filled correctly.** `_apply_status` reads `payment.get("failureReason")`, but the docs put it in `details.failureReason` / `details.failureMessage`. Today it always falls back to the status text.
2. **`settled`, `refunded` and `partially refunded` are not in `STATUS_MAP`,** so they map to `Pending`. If the first webhook we process (or a later re-check) already sees `settled`, the donation stays `Pending` although it was paid.
3. **`method` is documented as required,** but `create_payment` does not send it. It works today. We need to ask what to send for a hosted checkout where the donor picks the method (D11).

Items 1 and 2 are fixed in phase 1, each with a regression test (see the [phase 1 plan](phase-1-tracer-bullet.md)).

## Decisions

### Proposed (need approval)

- **Backend scheduling** (confirmed by Dibsy's docs, see the answer above): a Frappe daily scheduler job charges due subscriptions.
- **Our own card form with Dibsy.JS** for recurring donations, because this is the documented way to get a card token. One-off donations keep the hosted checkout.
- **Cards only for recurring**, because this is what the API supports. The recurring option shows only the card method. One-off donations keep every method.
- **Email is required for recurring donations,** because `POST /customers` requires `name` and `email`. Benefactor (anonymous) donors can still give recurring donations: the email is used only by Dibsy and for receipts, and is not shown publicly (P2).
- **One Donation per charge.** Every charge is an ordinary `Donation` linked to a new `Recurring Donation`. Project totals, the Donation Report, the target cap and the webhook keep working.
- **What we store.** Only the token id (`tk_…`, a `Password` field) and its display metadata (last 4, scheme, expiry). Never a card number. The token id is never returned by any guest API.
- **One Dibsy customer per subscription,** created with the subscription. It is simple, and deleting or voiding affects only that subscription. Reusing a customer per donor is possible later (one customer can hold several tokens).
- **No double charge.** At most one `Pending` charge per subscription. The scheduler takes a row lock and skips a subscription with a pending charge.
- **Retry policy.** Retry after 1 day, then 3 days. After 3 failures in a row, the subscription becomes `Failed` and the donor is notified. Values live in `Dibsy Settings` (P10).
- **Token expiry.** When the card `expiry` or the token `expiresAt` is before the next charge date, the donor is asked to save a new card, before the charge fails (phase 3).
- **Project closed or cap reached.** The charge is skipped, the subscription becomes `Paused`, and admin is notified. We don't charge and then refund (P5).
- **Cancellation** voids the token at Dibsy (`DELETE …/card-tokens/{tokenId}`), so no charge is possible even if our scheduler misbehaves. The Dibsy customer is kept, for its payment history.
- **Frequencies.** The list comes from P1. The scheduler uses `add_days` / `add_months` / `add_years`, so adding a cycle is a Select option and one branch of code.

## Data model

### New DocType: `Recurring Donation`

| Field | Type | Notes |
|---|---|---|
| `donation_project` | Link → Donation Project | reqd |
| `donation_program` | Link → Donation Program | fetched from the project |
| `amount` | Currency | reqd, per charge |
| `currency` | Data | from Dibsy Settings |
| `frequency` | Select | from P1, e.g. `Weekly / Monthly / Annual` |
| `status` | Select | `Pending Setup / Active / Paused / Failed / Cancelled`, read-only |
| `donor_name`, `donor_mobile`, `donor_email`, `is_anonymous` | as in Donation | `donor_name` and `donor_email` are reqd |
| `dibsy_customer_id` | Data, read-only | `ct_…` |
| `card_token` | Password, read-only | `tk_…`, never exposed |
| `card_scheme`, `card_last4` | Data, read-only | shown as "VISA •••• 4242" |
| `card_expiry` | Data, read-only | `MM/YY` |
| `token_expires_at` | Date, read-only | the token's own `expiresAt` |
| `start_date` | Date | date of the first successful charge |
| `next_charge_date` | Date, read-only, indexed | |
| `last_charge_date` | Date, read-only | |
| `failed_attempts` | Int, read-only | reset on success |
| `last_failure_reason` | Small Text, read-only | from `details.failureReason` / `failureMessage` |
| `cancelled_at`, `cancel_reason` | Datetime, Small Text | |
| `manage_token` | Data, read-only, unique | random secret for the donor's manage link |

### Changes to `Donation`

| Field | Type | Notes |
|---|---|---|
| `recurring_donation` | Link → Recurring Donation, read-only | empty for one-off donations |
| `sequence_type` | Select `oneoff / recurring`, read-only | as sent to Dibsy |
| `donation_frequency` | existing | copied from the subscription; options aligned with P1 |

### Changes to `Dibsy Settings`

| Field | Type | Notes |
|---|---|---|
| `enable_recurring` | Check | feature switch |
| `test_public_key`, `production_public_key` | Data | for Dibsy.JS in the browser; the public key is safe to expose (V3) |
| `allowed_frequencies` | Small Text or Table MultiSelect | which cycles the donor may choose |
| `max_failed_attempts` | Int | default 3 |
| `retry_after_days` | Data | e.g. `1,3` |

## Affected areas

- `afif/dibsy.py`: `create_customer()`, `list_card_tokens()`, `void_card_token()`, `charge_recurring()`, and the webhook. Plus the two gap fixes above.
- `afif/donation_api.py`: `create_donation()` accepts `frequency`; guest endpoints to view and cancel a subscription by `manage_token`.
- `afif/afif/doctype/recurring_donation/` (new), plus `donation/donation.json` and `dibsy_settings/dibsy_settings.json`.
- New `afif/recurring.py`: scheduling, retries, state changes and expiry checks. `afif/hooks.py` gets the daily job.
- Frontend: `DonationDialog.vue` (send `frequency`, show only allowed cycles, card-only and email-required for recurring, a Dibsy.JS card form that returns the `cardToken`); a public endpoint returning the Dibsy public key; a manage page `/recurring/<token>`; `src/locales/translations.js`.
- Notifications: setup confirmed, charge receipt, charge failed, card expiring, subscription paused / failed / cancelled.
- Donation Report: filter by `recurring_donation` / `sequence_type`.
- Workspace `Afif`: a shortcut to Recurring Donation.

## Phases

Tracer bullet first: phase 1 proves one monthly subscription end to end against the Dibsy sandbox, charged manually, before any scheduling.

1. [Phase 1: Tracer bullet, one monthly subscription charged manually](phase-1-tracer-bullet.md)
2. [Phase 2: Scheduling and configurable cycles](phase-2-scheduling.md)
3. [Phase 3: Failed payments, retries and card expiry](phase-3-failed-payments.md)
4. [Phase 4: Cancellation and donor self-service](phase-4-cancellation.md)

## Go-live prerequisites

- Recurring charges and the Vault are enabled on Afif's Dibsy merchant account, in test and production (D3).
- The Dibsy.JS (`/dibsy-js`) and Card tokens (`/on-demand-payments`) guides are read, and phase 1 is reconciled with them.
- `bench restart` on the server after the Python changes (gunicorn `--preload`), and `migrate` + `clear-cache` after the hooks and DocType changes.
- Donor-facing wording about saving the card and recurring charges is approved (P7).
- Until phase 1 ships, the frequency options in `DonationDialog.vue` are hidden (P8).

## Open questions

Status: **Answered** = from the pasted docs; **Partly**; **Open**.

### For Dibsy (docs or their team)

| # | Question | Status | Blocks |
|---|---|---|---|
| V1 | How is a card token created? | **Answered:** in the browser with Dibsy.JS and our public key → Vault → `cardToken`. Open detail: the exact Dibsy.JS calls and how to load it (`/dibsy-js` page). | Phase 1 |
| V2 | How does the first charge happen? | **Answered:** a payment with the token returns a checkout URL; the donor completes 3-D Secure once. Open detail: is the token attached to the customer by that first payment, or must it be created for the customer (`/on-demand-payments` page)? | Phase 1 |
| V3 | Which key is the public key: the existing `test_api_key` / `production_api_key` fields in Dibsy Settings, or a separate one? | **Open** | Phase 1 |
| D1 | Built-in subscription scheduling? | **Answered (docs):** no. "Your server charges the same card token whenever it needs to." | — |
| D2 | `sequenceType` values and the fields for a recurring charge | **Answered:** `oneoff` / `recurring`; `customerId` + `cardToken` + `method: creditcard`. Token comes from the Vault (V1). | — |
| D3 | Do recurring charges / the Vault need enabling on our merchant account? Are they available in test mode, and with which test cards? | **Open** | Phase 1, go-live |
| D4 | Customers API | **Answered:** create (`name`, `email` reqd), retrieve, delete, list payments, list card tokens. One customer can hold several tokens. | — |
| D5 | 3-D Secure on later charges | **Partly:** usually captured, but the bank can ask for 3-D Secure again. Open: how often does that happen, how do we see it in the response (status `open` + checkout link?), and how long does that checkout stay valid? | Phases 1, 3 |
| D6 | Revoke a token / cancel | **Answered:** `DELETE /v2/customers/{id}/card-tokens/{tokenId}`. Open part: does `DELETE /customers/{id}` also void its tokens? | Phase 4 |
| D7 | The list of `details.failureReason` codes. Which are permanent (expired or stolen card) and which are temporary (insufficient funds)? Does Dibsy retry failed recurring charges itself? | **Partly:** the field location is known; the codes are not | Phase 3 |
| D8 | Can Apple Pay / Google Pay be used for recurring? | **Answered:** no; only `creditcard` takes a `cardToken`. | — |
| D9 | Card renewal: when a card is reissued, is the token updated? What decides the token's `expiresAt`, and can a token be renewed? | **Partly:** both `expiry` and `expiresAt` are exposed; renewal is unknown | Phase 3 |
| D10 | Webhooks for recurring charges: same per-payment `webhookUrl`? Any customer or token events? Is the source IP still `54.254.52.196`? Please send the `/webhooks` page. | **Open** | Phase 1 |
| D11 | `method` is documented as required on `POST /payments`, but our one-off checkout doesn't send it and works. What should we send when the donor picks the method on the hosted checkout? | **Open** | Phase 1 (gap 3) |
| D12 | What do `succeeded`, `settled` and `authorized` mean? Can a recurring charge stay `open` or `authorized`? Please send the `/status-changes` page. | **Open** | Phases 1, 3 |

### For the product owner / client

| # | Question | Blocks |
|---|---|---|
| P1 | Which cycles do we offer? The field today has `Daily / Monthly / Annual`, and the task mentions `Weekly`. Daily charges are costly in fees and fail more often. Suggested: `Weekly / Monthly / Annual`. | Phase 2 |
| P2 | Is recurring allowed for every project, or only some (e.g. open-ended programs, or projects with no Required Amount)? Is it OK that recurring donors must give a name and email (Dibsy requires them), even as benefactors? | Phase 1 |
| P3 | Does the donor need an account to manage subscriptions, or is a signed link by email/SMS enough? | Phase 4 |
| P4 | Can the donor change the amount, cycle or card, or only cancel (and then subscribe again)? | Phase 4 |
| P5 | When the project closes or reaches its target: pause the subscription, cancel it, or move it to another project or program? | Phases 2, 3 |
| P6 | Which charge day? The same day as the first charge (and what about the 29th to 31st?), or a fixed day for everyone? | Phase 2 |
| P7 | Donor communication: the consent text, and a receipt for each charge (email, SMS, both?). | Phases 1, 3 |
| P8 | Should the current frequency options in the donation dialog be hidden until this feature ships? They are shown today but have no effect. | Before phase 1 |
| P9 | Is an end date or a number of payments needed (e.g. "12 months"), or does it run until cancelled? | Phase 2 |
| P10 | Retry policy: are 3 attempts (after 1 and 3 days) acceptable? Who is notified internally when a subscription fails? | Phase 3 |

## Open items

- Refunds: Dibsy documents a refund API (`POST /v2/payments/{id}/refunds`). It is out of scope here, but it answers the refund question in `spec/donation_target_cap`.
- NAPS, Apple Pay and Google Pay stay one-off only.
