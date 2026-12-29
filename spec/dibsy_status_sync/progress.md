# Progress: Dibsy payment status sync

| Phase | Status | Commits |
|---|---|---|
| 1. Webhook retries, status map and failure reason | code done, tests not run | `af18ce6` |
| 1b. Forged webhook fix | code done, checked with a stand-in for Frappe, not run on a bench | `00daac8` |
| 2. Reconciliation job and dry run | code done, tests not run | `88392ce` |

## Deviations

- The reconciliation job writes only final statuses (Paid / Failed). Donations still `open` and refunded ones aren't re-saved or re-logged every hour. The dry run still reports them.
- 2026-12-29: a review of PR #18 found that a guest could mark a large unpaid donation Paid with a small paid payment, by sending a list as the payment id (also possible on `master`). The webhook now accepts only a plain payment id, and `_apply_status` refuses a payment whose `id` or `metadata.donation` is another donation's.
- The webhook looks up the donation before fetching from Dibsy, so payments that belong to no donation cost no API call.

## Verification

- Done: `python -m py_compile`, and `ruff check` on the changed files. The only remaining finding is the existing `BLE001` in `create_payment`.
- **Not done:** the unit tests (`afif/tests/test_dibsy.py`) were not run, because there is no Frappe bench in the development container. Run on the dev bench:
  `bench --site afif.akwad.qa run-tests --module afif.tests.test_dibsy`
- **Not done:** the revert check (each fix reverted, its test failing), the manual webhook check on the test site, and the production dry run.

## Open issues

- Run the production dry run and review it with finance before relying on the hourly job (see plan.md → Go-live).
