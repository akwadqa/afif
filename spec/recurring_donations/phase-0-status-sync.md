# Phase 0: Payment status sync fixes (existing one-off flow)

> Delivered separately on branch `fix/dibsy-status-sync` (spec in `spec/dibsy_status_sync`), because it fixes the live one-off flow. This phase is done when that branch is merged.

## Goal

A donation's status always catches up with Dibsy's, even when a webhook fails or is missed. Recurring charges rely on this, and it fixes donations stuck in `Pending` today.

## Scope

- **Webhook errors become retries.** When re-fetching the payment or saving the Donation fails, the webhook answers with an error (5xx), so Dibsy retries it (9 retries over about 8.5 h). An unknown payment id or an empty body still gets `200`, because a retry wouldn't help.
- **Status map.** Add `settled` → `Paid`. Add `refunded` and `partially refunded`, which never downgrade a `Paid` donation. Keep `on hold` → `Pending`.
- **Failure reason.** Store `details.failureReason` and `details.failureMessage` in `failure_reason`.
- **Reconciliation job** (hourly): `Pending` donations that have a `gateway_transaction_id` and were created more than 30 minutes ago (the checkout lives 15 minutes) and less than 7 days ago are re-fetched with `GET /v2/payments/{id}`, and the same status logic is applied. It is limited to a batch size per run, and one failure doesn't stop the batch.
- A read-only report of what reconciliation would change, for checking production before enabling it.

## Files

- `afif/dibsy.py`, `afif/hooks.py`
- `afif/tests/test_dibsy.py` (new)

## Tests

Dibsy is mocked. Each fix is checked by reverting it and seeing its test fail.

- The webhook returns an error when the fetch raises, and `200` when the payment id is unknown.
- `settled` marks a Pending donation `Paid`. `refunded` doesn't downgrade a `Paid` donation.
- A failed payment stores `details.failureReason` and `failureMessage`.
- Reconciliation updates a stuck Pending donation, and skips recent, old and finished ones.

## Done when

The tests pass, and on the test environment a donation whose webhook was dropped is corrected by the reconciliation job.
