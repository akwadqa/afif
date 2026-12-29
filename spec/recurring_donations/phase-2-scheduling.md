# Phase 2: Scheduling, cycles and reminders

Dibsy has no subscription scheduling (see [plan.md](plan.md#answer-who-schedules)), so our backend decides when to charge.

## Goal

Active subscriptions are charged automatically on their due date, for weekly, monthly and annual cycles, with a reminder before and a receipt after each charge, and without double charging.

## Scope

- Due dates, computed from `start_date` (the anchor) and the number of cycles, so they don't drift (P6, once approved):
  - Monthly: the same day of the month, or the last day of shorter months.
  - Weekly: every 7 days.
  - Annual: the same date, with Feb 29 → Feb 28.
- New `afif/recurring.py` `charge_due_subscriptions()`, run daily:
  - Selects `Active` subscriptions with `next_charge_date <= today`.
  - Per subscription: row lock, skip if a `Pending` charge exists, then `charge_recurring`. One error doesn't stop the batch.
  - Project closed, or the amount above what is left: the subscription is stopped (`Cancelled`, reason "Project closed"), the token is voided, and the donor is notified.
- `send_charge_reminders()`, run daily: 3 days before monthly and annual charges, 1 day before weekly ones (from settings). It tells the donor the amount and date and includes the manage link. `reminder_sent_for` makes sure it is sent once per charge.
- A receipt (SMS/email) after each successful charge.

## Files

- `afif/recurring.py` (new), `afif/hooks.py`, `afif/dibsy.py`
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- Notification templates

## Tests

- Due dates for each cycle: Jan 31 monthly, Feb 29 annual, and weekly across month ends. No drift after 12 cycles.
- Only due `Active` subscriptions are charged. Running the job twice on the same day charges once.
- A closed project stops the subscription and voids the token.
- One error doesn't block the others.
- Each reminder is sent once, on the right day.

## Done when

The tests pass. On the test environment, `bench execute afif.recurring.charge_due_subscriptions` charges a subscription due today and moves its date forward, and the reminder and receipt arrive.
