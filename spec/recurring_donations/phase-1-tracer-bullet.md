# Phase 1: Tracer bullet, one monthly subscription charged manually

## Goal

On any project, a donor picks "Monthly", gives a name and email, ticks the consent box, enters a card in the Dibsy.JS form and completes 3-D Secure. A `Recurring Donation` becomes `Active` with a Dibsy customer and a validated card token. An admin clicks **Charge now**, and a `Donation` is charged on demand (`sequenceType: recurring`) and marked `Paid`. Every layer (frontend → API → Dibsy → webhook → DocTypes) is proven, with no scheduler yet.

## Prerequisites

- Phase 0 done. Phase 1 is built on `fix/dibsy-status-sync` (PR #17), which is merged into this branch.
- To close the phase: the Dibsy test environment from [plan.md](plan.md#testing-environment).

## Scope

- DocType `Recurring Donation` ([plan.md](plan.md#data-model)). Statuses used here: `Pending Setup`, `Active`.
- Donation: `recurring_donation` and `sequence_type`; `donation_frequency` options `One-Time / Weekly / Monthly / Annual`.
- Dibsy Settings: `enable_recurring`, public keys (replaced in phase 4 by the existing `test_api_key` / `production_api_key`). A guest endpoint returns the public key for the current environment.
- `afif/dibsy.py`:
  - `create_customer(subscription)`: `POST /v2/customers` (`name`, `email`, `phone`, `metadata.recurringDonation`).
  - `charge_recurring(subscription)`: creates a `Donation` (`sequence_type = recurring`) and calls `POST /v2/payments` with `amount`, `description`, `method: creditcard`, `sequenceType: recurring`, `customerId`, `cardToken`, `redirectUrl`, `webhookUrl` and `metadata` (donation, subscription). It applies the create-response status at once (`succeeded`, `failed`, or `open` with a checkout link).
  - `list_card_tokens(customer_id)`: fills `card_scheme`, `card_last4`, `card_expiry` and `token_expires_at` after activation.
  - Webhook: for a recurring Donation, also updates the subscription. The first `succeeded` sets `Active` and `start_date`. Later ones set `last_charge_date`.
- `create_donation(..., frequency, card_token, consent)`: for a recurring frequency, it requires a name, an email, a `card_token` and `consent=1`. It creates the subscription (with the consent details) and the customer, makes the first charge in the same request (the token lives 15 minutes), and returns the 3-D Secure checkout URL. A failed or abandoned first charge leaves the subscription `Pending Setup`, and it is never charged. One-off donations are unchanged.
- Desk: **Charge now** on `Recurring Donation` (System Manager only).
- Frontend `DonationDialog.vue`:
  - Un-hide the recurrence card and change its options to One-time / Weekly / Monthly / Annual. They are shown when `enable_recurring` is on, for every project.
  - With a recurring choice: the name and email are required, the consent checkbox is required, and the Dibsy.JS card form replaces the hosted checkout. The form loads `dibsy-2.0.0.js` on demand, calls `Dibsy(publicKey, { locale: 'en_US' })`, mounts the 4 fields and sends `dibsy.cardToken()` to `create_donation`.
  - The fields are styled with `#34B0EE`. Field errors are shown under each field. All new strings are in `translations.js` (ar/en).

## Files

- `afif/afif/doctype/recurring_donation/` (new: json, py, js, test)
- `afif/afif/doctype/donation/donation.json`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- `afif/dibsy.py`, `afif/donation_api.py`, `afif/tests/test_dibsy.py`
- `frontend/src/components/donation/DonationDialog.vue`, `frontend/src/data/donation.js`, `frontend/src/locales/translations.js`
- `frontend/src/components/donation/DibsyCardForm.vue`, `frontend/src/utils/dibsy.js` (added during the phase)
- `afif/afif/doctype/donation_project/donation_project.py` (`get_open_project`, shared with Charge now)

## Tests

Dibsy is mocked.

- A recurring request without an email, a token or consent is refused. A valid one creates a `Pending Setup` subscription and a customer, and returns the checkout URL.
- `charge_recurring` sends the documented fields and handles `succeeded`, `failed` and `open`.
- The first `succeeded` activates the subscription. A failed or expired first charge doesn't, and it is never charged.
- No guest response contains `card_token` or `dibsy_customer_id`.
- One-off donations behave exactly as before.

**Manual, on the test environment:** card `4242 4242 4242 4242` → 3-D Secure → `Active` → **Charge now** → `Paid`. Card `2223 0000 0000 0007` → failed. The IDs are recorded in `progress.md`.

## Done when

The tests pass, `yarn build` passes, Biome reports no new errors (the frontend already had Biome errors before this work), and the manual cases pass on the test environment.
