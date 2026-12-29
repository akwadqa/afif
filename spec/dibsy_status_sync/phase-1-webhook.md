# Phase 1: Webhook retries, status map and failure reason

## Goal

A webhook that can't be processed is retried by Dibsy, every documented Dibsy status maps correctly, and the real failure reason is stored.

## Scope

- `STATUS_MAP`: add `settled` → Paid and `on hold` → Pending. `refunded`, `partially refunded` and unknown statuses leave the donation unchanged and write an Error Log.
- `_apply_status`: reads `details.failureReason` / `details.failureMessage`. It is applied under a row lock (re-read with `for_update`), and `Paid` stays final.
- `dibsy_webhook`:
  - No id, or a `resource` other than `payment` → `200`.
  - No matching donation → `200`, with an Error Log.
  - Fetch or save error → Error Log, then re-raise, so the answer is non-2xx and Dibsy retries.

## Files

- `afif/dibsy.py`
- `afif/tests/test_dibsy.py`

## Tests

`fetch_payment` is mocked.

- `settled` marks a Pending donation Paid and credits the project once.
- `refunded` and unknown statuses leave the donation unchanged. A `Paid` donation is never downgraded.
- A failed payment stores `insufficient_funds: There is an insufficient balance…`.
- The webhook raises when the fetch raises (so the answer is non-2xx), and returns `OK` for an unknown payment id and for an empty body.

Each fix is checked by reverting it and seeing its test fail.

## Done when

The tests pass on the dev bench, and a webhook sent to the test site with Dibsy unreachable gets an error answer.
