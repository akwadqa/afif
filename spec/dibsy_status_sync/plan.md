# Dibsy payment status sync

## Problem

Some donations stay `Pending` in production after the donor paid, failed or left the checkout. The Dibsy integration has no way to catch up when a webhook is lost:

1. **The webhook always answers `200 OK`.** Its `except` branch returns `"OK"`, so when re-fetching the payment or saving the Donation fails, Dibsy believes it was delivered and doesn't retry. Dibsy retries any non-2xx answer 9 times over about 8 h 31 min.
2. **Nothing re-checks Pending donations.** Dibsy's docs: after the last retry the webhook is dead, and "you then need to fetch the latest state from the API".
3. **Statuses missing from `STATUS_MAP` become `Pending`.** `settled` (funds paid out, after `succeeded`) leaves a paid donation `Pending` when the `succeeded` webhook was missed. Any unknown status can also move a `Failed` donation back to `Pending`.
4. **`failure_reason` holds the status, not the reason.** Dibsy returns it in `details.failureReason` / `details.failureMessage`, but the code reads a top-level `failureReason`.
5. **A webhook and a retry (or the new job) can process the same payment at once.** Both can see `Pending` and save `Paid`, which credits the project twice.

These causes are inferred from the code and the Dibsy docs (Webhooks, Status changes, Errors). They have not been checked against production data. The dry run in phase 2 shows the real Dibsy status of each stuck donation before anything is changed.

## Decisions

- **Status mapping** (from Dibsy's Status changes page):

  | Dibsy status | Donation status |
  |---|---|
  | `succeeded`, `settled` | Paid |
  | `failed`, `cancelled`, `expired` | Failed |
  | `open`, `authorized`, `on hold` | Pending |
  | `refunded`, `partially refunded`, unknown | **unchanged**, logged for review |

  `Paid` stays final, as today. Refunds are handled by finance in the Dibsy dashboard, so a refund never changes the donation automatically.
- **The webhook signals failure.** It returns an error (an HTTP 5xx, because the exception is re-raised) when fetching or saving fails, so Dibsy retries. A body with no id, a non-payment resource, or a payment with no matching donation still gets `200`, because retrying can't help.
- **Row lock.** The donation row is locked (`for_update`) while its status is applied, so concurrent updates can't credit a project twice.
- **Reconciliation job, hourly.** It re-fetches `Pending` donations that have a `gateway_transaction_id`, were created more than 30 minutes ago (the checkout lives 15 minutes) and less than 7 days ago, at most 100 per run, oldest first. Each donation is committed on its own, and one error doesn't stop the run.
- **Dry run first.** The same function with `dry_run=1` changes nothing and returns what it would change. It can look further back (`max_age_days`), to inspect the existing stuck donations in production before the job is enabled.

## Affected areas

- `afif/dibsy.py`: `STATUS_MAP`, `_apply_status`, `dibsy_webhook`, new `reconcile_pending_donations`
- `afif/hooks.py`: `scheduler_events.hourly`
- `afif/tests/test_dibsy.py` (new)
- No DocType, frontend or API payload changes.

## Phases

1. [Phase 1: Webhook retries, status map and failure reason](phase-1-webhook.md)
2. [Phase 2: Reconciliation job and dry run](phase-2-reconciliation.md)

## Go-live

- `bench restart` (gunicorn `--preload` and the scheduler workers load the code at start), then `migrate` and `clear-cache` for the new scheduler event.
- Run the dry run on production and review it before relying on the hourly job:
  `bench --site afif.akwad.qa execute afif.dibsy.reconcile_pending_donations --kwargs "{'dry_run': 1, 'max_age_days': 365, 'limit': 1000}"`
- Finance reviews donations whose Dibsy status is `refunded` or `partially refunded`.

## Related

- `spec/recurring_donations`: recurring charges depend on this fix. There it is listed as phase 0.
