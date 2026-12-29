# Phase 2: Scheduling and configurable cycles

Dibsy has no subscription scheduling (see [plan.md](plan.md#answer-who-schedules)), so our backend decides when to charge.

## Goal

Active subscriptions are charged automatically on their due date, for every allowed cycle, without double charging.

## Scope

- `Recurring Donation.frequency` options from P1 (e.g. `Weekly / Monthly / Annual`). `Donation.donation_frequency` is aligned to the same options.
- Dibsy Settings: `allowed_frequencies`. The frontend shows only those.
- `next_charge_date`: set from `start_date` when activated, then moved forward one cycle after each successful charge (`add_days(7)`, `add_months(1)`, `add_years(1)`). The rule for the 29th to 31st follows P6.
- New `afif/recurring.py` `charge_due_subscriptions()`, run from `scheduler_events.daily`:
  - Selects `Active` subscriptions with `next_charge_date <= today`.
  - Per subscription: row lock, skip if it already has a `Pending` charge, then call `charge_recurring`. One failure doesn't stop the batch, and each one is logged.
  - Project checks: if the project is `Closed` or the amount is above what is left, skip the charge and set the subscription to `Paused` (P5).
- Pre-charge reminder: `reminder_days_before` (P11) days before `next_charge_date`, the donor is told the amount and date, with the manage link. `reminder_sent_for` makes sure it is sent once per charge.
- Receipt after each successful charge (Dibsy recommends a notice before and after every charge).
- Optional end date / number of charges, if P9 requires it.

## Files

- `afif/recurring.py` (new), `afif/hooks.py`
- `afif/afif/doctype/recurring_donation/recurring_donation.json` / `.py`
- `afif/afif/doctype/donation/donation.json`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- `frontend/src/components/donation/DonationDialog.vue`, `frontend/src/locales/translations.js`

## Tests

- `next_charge_date` is correct for each cycle, including month ends and leap years.
- Only due, Active subscriptions are charged. Paused, Cancelled and Failed ones are not.
- Running the job twice on the same day charges once.
- A closed project, or one with too little left, pauses the subscription and doesn't charge it.
- One subscription raising an error doesn't block the others.
- The reminder is sent once per charge date, on the right day.

## Done when

The tests pass. On the sandbox, a subscription with `next_charge_date` set to today is charged by `bench execute afif.recurring.charge_due_subscriptions`, and its date moves forward one cycle.
