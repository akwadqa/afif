# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 1. Tracer bullet (manual charge) | todo | |
| 2. Scheduling and cycles | todo | |
| 3. Failed payments, retries and card expiry | todo | |
| 4. Cancellation and self-service | todo | |

## Deviations

- 2026-12-29: plan reconciled with the Dibsy docs (Payments, Customers, Card tokens, How payments work, On-demand card payments, Dibsy.JS):
  - Dibsy has no subscription scheduling: "your server charges the same card token whenever it needs to". Our backend schedules.
  - `sequenceType` is `oneoff` / `recurring` only. Recurring is cards only. Customers require an email.
  - The card token is created in the browser with Dibsy.JS (valid 15 minutes). The first `recurring` payment validates it through 3-D Secure. Later charges return `succeeded` / `failed` / `open` (step-up) in the create response.
  - Dibsy requires recorded consent and recommends a notice before and after each charge, which adds consent fields and a pre-charge reminder.
  - Cancelling voids the card token.

## Open issues

- **Before phase 1:** on-demand payments enabled on the Dibsy test account (ask Dibsy Customer Success), and the test public key (V3).
- Helpful: the `/webhooks`, `/status-changes` and `/errors` pages, and D11. D5, D7 and D9 are needed for phase 3. V4 (Arabic and RTL in Dibsy.JS) affects the UX.
- Waiting on product answers P1 to P11.
- The frequency options in `DonationDialog.vue` are shown today but have no effect (P8).
- Two gaps found in `dibsy.py` (wrong `failureReason` path; `settled` maps to `Pending`). They are fixed in phase 1.
