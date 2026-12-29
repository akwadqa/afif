# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 1. Tracer bullet (manual charge) | todo | |
| 2. Scheduling and cycles | todo | |
| 3. Failed payments, retries and card expiry | todo | |
| 4. Cancellation and self-service | todo | |

## Deviations

- 2026-12-29: plan reconciled with the Dibsy Payments, Customers and Card tokens pages. Dibsy has no subscription scheduling, so our backend schedules the charges. `sequenceType` has no `first` value. Recurring is cards only. Customers require an email. Cancelling voids the card token.

## Open issues

- **Blocked:** the Vault API page and answers to V1 and V2 (how a card token is created, and how the first charge happens). Still needed from Dibsy: the `/webhooks` and `/status-changes` pages, plus D3, D5, D7, D9 and D11.
- Waiting on product answers P1 to P10.
- The frequency options in `DonationDialog.vue` are shown today but have no effect (P8).
- Two gaps found in `dibsy.py` (wrong `failureReason` path; `settled` maps to `Pending`). They are fixed in phase 1.
