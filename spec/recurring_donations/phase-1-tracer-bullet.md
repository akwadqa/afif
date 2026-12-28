# Phase 1: Tracer bullet, one monthly subscription charged manually

## Goal

A donor picks "Monthly" in the donation dialog and pays once through the Dibsy checkout. A `Recurring Donation` becomes `Active` with a saved `cardToken`. An admin clicks **Charge now** on it, and a second `Donation` is charged with `sequenceType: recurring` and marked `Paid` by the webhook. Every layer (frontend → API → Dibsy → webhook → DocTypes) is proven against the Dibsy sandbox, with no scheduler yet.

## Prerequisites

- Answers to D1 to D4 (and D10). The payloads below are **unverified** until then.
- Recurring enabled on the Dibsy test merchant account (D3).

## Scope

- DocType `Recurring Donation` with the fields in [plan.md](plan.md#data-model). Statuses used in this phase: `Pending Setup`, `Active`.
- Donation: `recurring_donation` and `sequence_type` fields.
- Dibsy Settings: `enable_recurring`.
- `afif/dibsy.py`:
  - `create_customer(subscription)` → stores `dibsy_customer_id`.
  - `create_payment(donation, sequence_type="oneoff")`: for `first`, sends `customerId` and `sequenceType: first` (unverified names).
  - `charge_recurring(subscription)`: creates a `Donation` (`sequence_type = recurring`) and calls `POST /payments` with `sequenceType: recurring`, `customerId` and `cardToken`, with no redirect. It stores `gateway_transaction_id`.
  - Webhook: when a `first` payment is `Paid`, read the card token (D2) into `card_token`, then set the subscription to `Active`, with `start_date` and `last_charge_date`. The existing behavior for `Paid` / `Failed` donations is unchanged.
- `afif/donation_api.py` `create_donation(..., frequency="One-Time")`: for `Monthly` (only this cycle in this phase) it creates the subscription and the customer first, then the first payment. It refuses this when `enable_recurring` is off.
- Desk: a **Charge now** button on `Recurring Donation` (System Manager only) that calls `charge_recurring`.
- Frontend `DonationDialog.vue`: send `frequency`. Show only Monthly (when recurring is enabled), and a short "your card will be saved for monthly charges" note (translated).

## Files

- `afif/afif/doctype/recurring_donation/` (new: json, py, js, test)
- `afif/afif/doctype/donation/donation.json`
- `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- `afif/dibsy.py`, `afif/donation_api.py`
- `frontend/src/components/donation/DonationDialog.vue`, `frontend/src/data/donation.js`, `frontend/src/locales/translations.js`

## Tests

Dibsy is mocked in the unit tests.

- `create_donation` with `Monthly` creates a `Pending Setup` subscription, a customer and a `first` payment. With `One-Time`, the behavior is unchanged.
- The webhook on a paid `first` payment stores the token and activates the subscription. On a failed `first` payment, the subscription stays `Pending Setup` and is never charged.
- `charge_recurring` sends `sequenceType: recurring` with `customerId` and `cardToken`, and links the new Donation.
- `card_token` is not present in any guest API response.
- Manual sandbox run: the full flow above, with the IDs recorded in `progress.md`.

## Done when

The tests pass, the frontend builds (`yarn build`, `yarn lint`), and the sandbox run shows two Paid donations linked to one Active subscription. The plan is updated with the real Dibsy field names.
