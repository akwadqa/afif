# Phase 1: Tracer bullet, one monthly subscription charged manually

## Goal

A donor picks "Monthly" in the donation dialog, gives a name and email, and saves a card. A `Recurring Donation` becomes `Active` with a Dibsy customer and a card token. An admin clicks **Charge now**, and a `Donation` is charged with `sequenceType: recurring` and marked `Paid` by the webhook. Every layer (frontend → API → Dibsy → webhook → DocTypes) is proven against the Dibsy sandbox, with no scheduler yet.

## Prerequisites

- The Vault API page, and answers to **V1** (how a token is created) and **V2** (how the first charge happens). The card-saving step below can't be designed until then.
- Answers to D3 (sandbox enabled, test cards), D5, D10, D11 and D12.

## Scope

### Gap fixes in `dibsy.py` (one-off donations benefit too)

Each fix gets a regression test, checked by reverting the fix.

- Read the failure reason from `details.failureReason` / `details.failureMessage`.
- Add `settled` → `Paid` to `STATUS_MAP`. Add `refunded` and `partially refunded`, which don't downgrade a `Paid` donation, as today.

### Recurring

- DocType `Recurring Donation` with the fields in [plan.md](plan.md#data-model). Statuses used here: `Pending Setup`, `Active`.
- Donation: `recurring_donation` and `sequence_type` (`oneoff / recurring`) fields.
- Dibsy Settings: `enable_recurring`.
- `afif/dibsy.py`:
  - `create_customer(subscription)`: `POST /v2/customers` with `name`, `email`, `phone`, and `metadata.recurringDonation` → `dibsy_customer_id`.
  - `create_card_token(...)`: **depends on V1.**
  - `list_card_tokens(customer_id)`: `GET /v2/customers/{id}/card-tokens`. Fills `card_scheme`, `card_last4`, `card_expiry` and `token_expires_at`, and confirms the saved token belongs to that customer.
  - `charge_recurring(subscription)`: creates a `Donation` (`sequence_type = recurring`), then `POST /v2/payments` with `amount`, `description`, `method: creditcard`, `sequenceType: recurring`, `customerId`, `cardToken`, `redirectUrl`, `webhookUrl` and `metadata` (donation, subscription). Stores `gateway_transaction_id`.
  - Webhook: unchanged for one-off payments. For a recurring Donation it also updates the subscription (`last_charge_date`, and `start_date` on the first success).
- The first charge follows V2: either `charge_recurring` right after the token is saved, or a checkout that saves the card.
- `afif/donation_api.py` `create_donation(..., frequency="One-Time")`: for `Monthly` (the only cycle in this phase) it requires a name and email, creates the subscription and the customer, then starts the card-saving step. It is refused when `enable_recurring` is off.
- Desk: a **Charge now** button on `Recurring Donation` (System Manager only).
- Frontend `DonationDialog.vue`: send `frequency`. Show Monthly only when recurring is enabled. With Monthly, the name and email are required, the method is card only, and a translated note explains that the card will be saved for monthly charges. Plus the card-saving UI from V1.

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
- `charge_recurring` sends `sequenceType: recurring`, `method: creditcard`, `customerId` and `cardToken`, and links the new Donation.
- The webhook on a paid recurring Donation updates the subscription. A failed one leaves the subscription unchanged in this phase.
- No guest API response contains the `card_token` or `dibsy_customer_id`.
- Manual sandbox run: the full flow, with the IDs (`ct_…`, `tk_…`, `pt_…`) recorded in `progress.md`.

## Done when

The tests pass, the reverted gap fixes make their tests fail, the frontend builds (`yarn build`, `yarn lint`), and the sandbox run shows a Paid recurring Donation linked to an Active subscription. The plan is updated with the real Vault flow.
