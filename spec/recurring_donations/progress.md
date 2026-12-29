# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 1. Tracer bullet (manual charge) | todo | |
| 2. Scheduling and cycles | todo | |
| 3. Failed payments, retries and card expiry | todo | |
| 4. Cancellation and self-service | todo | |

## Deviations

- 2026-12-29: plan reconciled with the Dibsy Payments, Customers and Card tokens pages. Dibsy has no subscription scheduling, so our backend schedules the charges. `sequenceType` has no `first` value. Recurring is cards only. Customers require an email. Cancelling voids the card token.
- 2026-12-29: "How payments work" confirms backend scheduling ("your server charges the same card token whenever it needs to"). Card tokens are created in the browser with Dibsy.JS, the first payment needs 3-D Secure once, and later charges may ask for 3-D Secure again.

## Open issues

- Needed before phase 1: the `/dibsy-js` and `/on-demand-payments` guides (the exact calls), the public key (V3), the `/webhooks` and `/status-changes` pages, and D3 and D11. D5, D7 and D9 are needed for phase 3.
- Waiting on product answers P1 to P10.
- The frequency options in `DonationDialog.vue` are shown today but have no effect (P8).
- Two gaps found in `dibsy.py` (wrong `failureReason` path; `settled` maps to `Pending`). They are fixed in phase 1.
