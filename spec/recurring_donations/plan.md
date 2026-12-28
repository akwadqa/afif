# Recurring donations (Dibsy)

## Requirement

A donor can choose a recurring donation (monthly, weekly, etc.). They enter their card once, on the first payment, and later payments are charged automatically through Dibsy's payment API, with no action from the donor.

The task asks for:

- Recurring payments using `sequenceType: recurring`.
- Customer identification (`customerId`) and saved card tokens (`cardToken`).
- Configurable payment cycles (monthly, weekly, etc.), within what the API supports.
- Payment status updates through webhooks.
- Handling of failed payments and subscription cancellation (marked "to be reviewed").
- **Confirm whether Dibsy schedules subscriptions itself, or whether our backend must schedule the charges.**

Reference: https://dibsy.dev/payments

## Current state

- `Donation.donation_frequency` exists (`One-Time / Daily / Monthly / Annual`, default `One-Time`). There is no `Weekly`.
- `DonationDialog.vue` shows Monthly / Annual / Daily options, but **the chosen value is never sent**. `create_donation()` (`afif/donation_api.py`) has no frequency argument, so every donation is saved as `One-Time` even when the donor picks "monthly". Donors can believe they set up a recurring donation that does not exist.
- `afif/dibsy.py` only creates one-off checkout payments (`POST /payments` with `redirectUrl` and `webhookUrl`). The webhook takes the `id` from the body, re-fetches the payment server to server (`GET /payments/{id}`), finds the Donation by `gateway_transaction_id`, and never changes a donation that is already `Paid`. This design is kept and extended.
- `Dibsy Settings` has no recurring options.
- `hooks.py` already has a `scheduler_events.daily` entry, so backend scheduling is available.

## Dibsy documentation status

The Dibsy docs (dibsy.dev) refuse automated fetches (HTTP 403), so this plan was written **without reading them**. What we assume about the API is marked **(unverified)** below. Everything depends on the answers in [Open questions](#open-questions). Phase 1 must not start before D1 to D4 are answered.

Working assumption, based on the task wording and on the shape of the current integration (which matches the Mollie API: `amount.value`, `_links.checkout`, id-only webhooks):

1. Create a Dibsy customer for the donor → `customerId` (unverified: `POST /customers`).
2. The **first payment** goes through the normal hosted checkout (with 3DS), linked to the customer, and the card is saved → `cardToken` (unverified: `sequenceType: first`, and where the token is returned).
3. **Later payments** are merchant-initiated: `POST /payments` with `sequenceType: recurring`, `customerId` and `cardToken`, with no checkout page.
4. Each payment's result arrives on the existing webhook.

## Decisions

### Proposed (need approval)

- **Who schedules.** Two options, chosen by answer D1:
  - **Option A: Dibsy has a Subscriptions API.** We create the subscription once (amount, interval, start date). Dibsy charges on schedule, and we only handle webhooks, creating a Donation for each charge. Phase 2 shrinks to syncing status.
  - **Option B: Dibsy only charges a saved token.** Our backend schedules the charges with a Frappe scheduler job. **This plan assumes Option B**, because the task explicitly asks us to integrate `customerId` + `cardToken` + `sequenceType: recurring`, and says cycles are "subject to API capabilities".
- **One Donation per charge.** Every charge, including the first, is an ordinary `Donation` linked to a new `Recurring Donation` record. Project totals, the Donation Report, the target cap and the webhook keep working unchanged.
- **Card token storage.** `card_token` is a `Password` field (encrypted at rest), never returned by any API or shown in the frontend.
- **No double charge.** At most one `Pending` charge per subscription at a time. The scheduler skips a subscription that already has one, and takes a row lock before charging.
- **Retry policy (failed payments).** Retry after 1 day, then 3 days. After 3 failed attempts in a row, the subscription becomes `Failed` and the donor is notified. Counts and delays live in `Dibsy Settings`.
- **Project closed / cap reached.** If the project is `Closed`, or the charge is larger than what is left (`AmountExceedsRemainingError`), the charge is skipped and the subscription is `Paused`, and admin is notified. It is not charged and then refunded. (See P5.)
- **Cancellation.** Admin can cancel from the Desk. The donor cancels through a signed link sent by email/SMS (no login), unless P3 decides otherwise. On cancel, the token is revoked at Dibsy if the API supports it (D6).
- **Frequencies.** The final list depends on P1. The scheduler computes `next_charge_date` with `add_days` / `add_months` / `add_years`, so adding `Weekly` is a Select option and one branch of code.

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
| `donor_name`, `donor_mobile`, `donor_email`, `is_anonymous` | as in Donation | |
| `dibsy_customer_id` | Data, read-only | |
| `card_token` | Password, read-only | never exposed |
| `card_label` | Data, read-only | e.g. "Visa •••• 4242", if Dibsy returns it (D2) |
| `start_date` | Date | date of the first successful payment |
| `next_charge_date` | Date, read-only, indexed | |
| `last_charge_date` | Date, read-only | |
| `failed_attempts` | Int, read-only | reset on success |
| `last_failure_reason` | Small Text, read-only | |
| `cancelled_at`, `cancel_reason` | Datetime, Small Text | |
| `manage_token` | Data, read-only, unique | random secret for the donor's cancel link |

### Changes to `Donation`

| Field | Type | Notes |
|---|---|---|
| `recurring_donation` | Link → Recurring Donation, read-only | empty for one-off donations |
| `sequence_type` | Select `oneoff / first / recurring`, read-only | what was sent to Dibsy |
| `donation_frequency` | existing | copied from the subscription; options aligned with P1 |

### Changes to `Dibsy Settings`

| Field | Type | Notes |
|---|---|---|
| `enable_recurring` | Check | feature switch |
| `allowed_frequencies` | Small Text or Table MultiSelect | which cycles the donor may choose |
| `max_failed_attempts` | Int | default 3 |
| `retry_after_days` | Data | e.g. `1,3` |

## Affected areas

- `afif/dibsy.py`: `create_customer()`, a first-payment variant of `create_payment()`, `charge_recurring()`, token handling in the webhook, and optionally `revoke_card_token()`.
- `afif/donation_api.py`: `create_donation()` accepts `frequency`; new guest endpoints to view and cancel a subscription by `manage_token`.
- `afif/afif/doctype/recurring_donation/` (new), plus `donation/donation.json` and `dibsy_settings/dibsy_settings.json`.
- `afif/hooks.py`: a daily scheduler job `afif.recurring.charge_due_subscriptions` (Option B).
- New `afif/recurring.py`: scheduling, retries and state changes.
- Frontend: `DonationDialog.vue` (send `frequency`, show only allowed cycles, explain that the card will be saved); a new page to manage the subscription (`/recurring/<token>`); translations in `src/locales/translations.js`.
- Notifications: email/SMS for successful setup, a failed charge, a paused/failed subscription and a cancellation.
- Donation Report: a filter on `recurring_donation` / `sequence_type` (small, phase 4).
- Workspace `Afif`: a shortcut to Recurring Donation.

## Phases

Tracer bullet first: phase 1 proves one monthly subscription end to end against the Dibsy sandbox, charged manually, before any scheduling.

1. [Phase 1: Tracer bullet, one monthly subscription charged manually](phase-1-tracer-bullet.md)
2. [Phase 2: Scheduling and configurable cycles](phase-2-scheduling.md)
3. [Phase 3: Failed payments and retries](phase-3-failed-payments.md)
4. [Phase 4: Cancellation and donor self-service](phase-4-cancellation.md)

## Go-live prerequisites

- Recurring / tokenization is enabled on Afif's Dibsy merchant account (D3), in test and production.
- Answers D1 to D4 are received and this plan is reconciled with them.
- `bench restart` on the server after the Python changes (gunicorn `--preload`), and `migrate` + `clear-cache` after the hooks and DocType changes.
- Donor-facing wording about saving the card and recurring charges is approved (P7). Terms may need legal or compliance review.
- Until phase 1 ships, the frequency options in `DonationDialog.vue` are hidden (P8), because today they mislead donors.

## Open questions

### For Dibsy (from the docs or their team)

| # | Question | Blocks |
|---|---|---|
| D1 | Does Dibsy have built-in subscription scheduling (a Subscriptions API with interval / times / start date)? Or does it only charge a saved card token, so the merchant must schedule? | The whole design (Option A vs B), phase 2 |
| D2 | Exact recurring flow: the values of `sequenceType` (`oneoff` / `first` / `recurring`?). How the first payment saves the card. Where `cardToken` is returned (payment response, customer endpoint, webhook?). The required fields for a recurring charge (`customerId`, `cardToken`, `method`?). Is card brand / last 4 digits returned? | Phase 1 |
| D3 | Does recurring / tokenization need to be enabled on our merchant account? Is it available in the test environment with test cards? | Phase 1, go-live |
| D4 | Customers API: endpoints and fields (`POST /customers`, `GET /customers/{id}`). Can one customer hold several tokens? Should we reuse a customer per donor mobile/email? | Phase 1 |
| D5 | Are recurring charges merchant-initiated without 3DS? What happens if the issuer asks for authentication on a recurring charge? Is the result synchronous, or only through the webhook? | Phases 1 and 3 |
| D6 | Can a `cardToken` be deleted or revoked? Can a subscription (if D1 = yes) be cancelled or paused through the API? | Phase 4 |
| D7 | The list of statuses and `failureReason` codes for recurring payments. Which ones are permanent (expired card, stolen card) and which are temporary (insufficient funds)? Does Dibsy retry on its own? | Phase 3 |
| D8 | Can Apple Pay / Google Pay be saved for recurring use, or only cards? Does the hosted checkout limit the first payment to cards when `sequenceType: first`? | Phase 1, UX |
| D9 | Card expiry: does Dibsy update the token when the card is renewed (account updater), or do we have to ask the donor for a new card? | Phase 3 |
| D10 | Webhooks: is it the same `webhookUrl` per payment for recurring charges? Are there customer- or subscription-level events? Is the source IP still fixed (54.254.52.196)? | Phase 1 |

### For the product owner / client

| # | Question | Blocks |
|---|---|---|
| P1 | Which cycles do we offer? The field today has `Daily / Monthly / Annual`, and the task mentions `Weekly`. Daily charges are costly in fees and fail more often. Suggested: `Weekly / Monthly / Annual`. | Phase 2 |
| P2 | Is recurring allowed for every project, or only some (e.g. open-ended programs, or projects with no Required Amount)? | Phase 1 |
| P3 | Does the donor need an account to manage subscriptions, or is a signed link by email/SMS enough? | Phase 4 |
| P4 | Can the donor change the amount, cycle or card, or only cancel (and then subscribe again)? | Phase 4 |
| P5 | When the project closes or reaches its target: pause the subscription, cancel it, or move it to another project or program? | Phases 2 and 3 |
| P6 | Which charge day? The same day of month as the first payment (and what about the 29th to 31st?), or a fixed day for everyone? | Phase 2 |
| P7 | Donor communication: wording of the consent text, and receipts for each charge (email, SMS, both?). | Phases 1 and 3 |
| P8 | Should the current frequency options in the donation dialog be hidden until this feature ships? They are shown today but have no effect. | Before phase 1 |
| P9 | Is an end date or a number of payments needed (e.g. "12 months"), or does it run until cancelled? | Phase 2 |
| P10 | Retry policy: are 3 attempts (after 1 and 3 days) acceptable? Who is notified internally when a subscription fails? | Phase 3 |

## Open items

- If D1 = yes (Option A), phase 2 is rewritten to create and sync a Dibsy subscription instead of running our scheduler. Phases 3 and 4 are adjusted to the subscription API.
- Refunds are out of scope (no confirmed Dibsy refund API; see `spec/donation_target_cap`).
