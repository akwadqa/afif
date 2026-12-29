# Phase 1: Tracer bullet, one monthly subscription charged manually

## Goal

A donor picks "Monthly" in the donation dialog, gives a name and email, enters the card in a Dibsy.JS form, and completes 3-D Secure. A `Recurring Donation` becomes `Active` with a Dibsy customer and a card token. An admin clicks **Charge now**, and a `Donation` is charged with `sequenceType: recurring` and marked `Paid` by the webhook. Every layer (frontend → API → Dibsy → webhook → DocTypes) is proven against the Dibsy sandbox, with no scheduler yet.

## Prerequisites

- On-demand payments enabled on the Dibsy **test** account (D3), and the test public key (V3).
- Answers to D10, D11 and D12 (helpful; they don't block the tracer bullet).

## Scope

### Gap fixes in `dibsy.py` (one-off donations benefit too)

Each fix gets a regression test, checked by reverting the fix.

- Read the failure reason from `details.failureReason` / `details.failureMessage`.
- Add `settled` → `Paid` to `STATUS_MAP`. Add `refunded` and `partially refunded`, which don't downgrade a `Paid` donation, as today.

### Recurring

- DocType `Recurring Donation` with the fields in [plan.md](plan.md#data-model). Statuses used here: `Pending Setup`, `Active`.
- Donation: `recurring_donation` and `sequence_type` (`oneoff / recurring`) fields.
- Dibsy Settings: `enable_recurring` and the public keys. A guest endpoint returns the public key for the current environment.
- `afif/dibsy.py`:
  - `create_customer(subscription)`: `POST /v2/customers` with `name`, `email`, `phone`, and `metadata.recurringDonation` → `dibsy_customer_id`.
  - `list_card_tokens(customer_id)`: `GET /v2/customers/{id}/card-tokens`. Fills `card_scheme`, `card_last4`, `card_expiry` and `token_expires_at`, and confirms the saved token belongs to that customer.
  - `charge_recurring(subscription)`: creates a `Donation` (`sequence_type = recurring`), then `POST /v2/payments` with `amount`, `description`, `method: creditcard`, `sequenceType: recurring`, `customerId`, `cardToken`, `redirectUrl`, `webhookUrl` and `metadata` (donation, subscription). Stores `gateway_transaction_id`.
  - `charge_recurring` applies the `status` from the create response at once (`succeeded`, `failed`, or `open` for 3-D Secure), so the result doesn't depend only on the webhook.
  - Webhook: unchanged for one-off payments. For a recurring Donation it also updates the subscription (`last_charge_date`, and `start_date` on the first success).
- First charge: `create_donation` calls `charge_recurring` with the token from the browser (valid 15 minutes, so this happens in the same request), and returns Dibsy's checkout URL (`status: open`) so the donor completes 3-D Secure. The subscription becomes `Active` when the webhook sees that payment paid. If it fails, the subscription stays `Pending Setup` and is never charged.
- `afif/donation_api.py` `create_donation(..., frequency="One-Time")`: for `Monthly` (the only cycle in this phase) it requires a name, an email, a `card_token` and `consent=1`, then creates the subscription (storing the consent) and the customer, and makes the first charge. It is refused when `enable_recurring` is off.
- Desk: a **Charge now** button on `Recurring Donation` (System Manager only).
- Frontend `DonationDialog.vue`: send `frequency`. Show Monthly only when recurring is enabled. With Monthly, the name and email are required, the method is card only, and a translated note explains that the card will be saved for monthly charges. A Dibsy.JS card form replaces the hosted method choice: load `https://cdn.dibsy.one/js/dibsy-2.0.0.js` on demand, `await Dibsy(publicKey, { locale: 'en_US' })`, mount `cardHolder`, `cardNumber`, `expiryDate` and `verificationCode`, then send the result of `dibsy.cardToken()` to `create_donation`. Field errors from the `change` events are shown under each field (V4). The fields are styled with the brand colour `#34B0EE`. A required consent checkbox is added.

## Files

- `afif/afif/doctype/recurring_donation/` (new: json, py, js, test)
- `afif/afif/doctype/donation/donation.json`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- `afif/dibsy.py`, `afif/donation_api.py`
- `afif/tests/test_dibsy.py` (new: gap fixes, and recurring payloads)
- `frontend/src/components/donation/DonationDialog.vue`, `frontend/src/data/donation.js`, `frontend/src/locales/translations.js`

## Tests

Dibsy is mocked in the unit tests.

- Gap fixes: a failed payment stores `details.failureReason`; a payment re-fetched as `settled` marks the donation `Paid`.
- `create_donation` with `Monthly` and no email is refused. With an email, it creates a `Pending Setup` subscription and a customer. With `One-Time`, the behavior is unchanged.
- `charge_recurring` sends `sequenceType: recurring`, `method: creditcard`, `customerId` and `cardToken`, and links the new Donation. It handles each create-response status: `succeeded`, `failed` and `open`.
- `create_donation` with `Monthly` and no consent is refused.
- The webhook on a paid recurring Donation updates the subscription. A failed one leaves the subscription unchanged in this phase.
- No guest API response contains the `card_token` or `dibsy_customer_id`.
- Manual sandbox run with test card `4242 4242 4242 4242`: the first charge with 3-D Secure, then **Charge now** (direct capture). Then a subscription with `2223 0000 0000 0007` (insufficient funds). The IDs (`ct_…`, `tk_…`, `pt_…`) are recorded in `progress.md`.

## Done when

The tests pass, the reverted gap fixes make their tests fail, the frontend builds (`yarn build`, `yarn lint`), and the sandbox run shows a Paid recurring Donation linked to an Active subscription. Deviations are recorded in `progress.md`.
