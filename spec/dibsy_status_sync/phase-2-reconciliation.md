# Phase 2: Reconciliation job and dry run

## Goal

A donation left `Pending` by a lost webhook is corrected within an hour, and the existing stuck donations can be inspected safely first.

## Scope

- `afif.dibsy.reconcile_pending_donations(dry_run=0, max_age_days=7, min_age_minutes=30, limit=100)`:
  - Selects `Pending` donations that have a `gateway_transaction_id` and were created between `max_age_days` ago and `min_age_minutes` ago, oldest first, up to `limit`.
  - For each, it fetches the payment from Dibsy. In a dry run it only records `{donation, reference_id, created, dibsy_status, would_become}`. Otherwise it applies the status through `_apply_status`, then commits.
  - A fetch error is recorded and the run continues.
  - It returns a summary (counts per resulting status, plus errors), and also the rows in a dry run.
- `hooks.py`: `scheduler_events["hourly"]` runs it with the defaults.

## Files

- `afif/dibsy.py`, `afif/hooks.py`
- `afif/tests/test_dibsy.py`

## Tests

`fetch_payment` is mocked.

- A stuck donation whose payment `succeeded` becomes Paid. One that `expired` becomes Failed.
- Donations that are too recent, too old, already final, or without a transaction id are skipped.
- A dry run changes nothing and reports the would-be status.
- One fetch error doesn't stop the others.

## Done when

The tests pass on the dev bench. On the test site, a donation whose webhook was blocked is fixed by `bench execute afif.dibsy.reconcile_pending_donations`, and the dry run output is reviewed.
