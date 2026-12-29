# Progress: Recurring donations (Dibsy)

| Phase | Status | Commits |
|---|---|---|
| 0. Payment status sync fixes | moved to branch `fix/dibsy-status-sync` (`spec/dibsy_status_sync`) | |
| 1. Tracer bullet (manual charge) | todo | |
| 2. Scheduling, cycles and reminders | todo | |
| 3. Failed payments, retries and card expiry | todo | |
| 4. Cancellation and self-service | todo | |

## Deviations

- 2026-12-29: plan reconciled with the Dibsy docs (Payments, Customers, Card tokens, How payments work, On-demand payments, Dibsy.JS, Webhooks, Status changes, Errors). Our backend schedules. Recurring is cards only, through Dibsy.JS. Consent is recorded.
- 2026-12-29: product decisions recorded in the plan (cycles, all projects, until cancelled, stop on project close, retries, reminders, cancel-only self-service by SMS/email).
- 2026-12-29: phase 0 added. The webhook always answers 200, so Dibsy never retries a failed one. Pending donations are never re-checked, and `settled` maps to Pending.

## Open issues

- The Dibsy test environment (on-demand enabled, keys) is needed to close each phase.
- Remaining questions for Dibsy and the client are tracked in the task comments, outside this repository.
