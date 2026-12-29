# Phase 2: Scheduling, cycles and reminders

Dibsy has no subscription scheduling (see [plan.md](plan.md#answer-who-schedules)), so our backend decides when to charge.

## Goal

Active subscriptions are charged automatically on their due date, for weekly, monthly and annual cycles, with a reminder before and a receipt after each charge, and without double charging.

## Decisions (2026-12-29)

- **Due dates (P6, approved)** are computed from `start_date` (the anchor) and the number of cycles, so they don't drift:
  - Monthly: the same day of the month, or the last day of shorter months (Jan 31 → Feb 28 → Mar 31).
  - Weekly: every 7 days.
  - Annual: the same date, with Feb 29 → Feb 28.
- **Next date after a paid charge:** the first anchored date after `max(today, previous next_charge_date)`. The first charge, an on-time charge, a late one (a step-up completed days later, or the scheduler was down) and an early **Charge now** all land on the right next cycle. Missed cycles are skipped, never charged in a batch.
- **A failed scheduled charge** leaves `next_charge_date` unchanged in this phase, so the job tries again the next day. Phase 3 replaces this with the 1 day / 3 days / `Failed` policy. Nothing goes live before phase 3 (one PR for the feature).
- **At most one attempt a day:** a subscription that already has a charge created today is skipped, so running the job twice charges once, even after a failed charge.
- **Project closed, or the amount above what is left:** the subscription is stopped (`Cancelled`, reason "Project closed" or "Amount above what the project still needs", each with its own message), the card token is voided at Dibsy, `card_token` is cleared, and the donor is notified.
- **Project unpublished:** the subscription is kept, because unpublishing can be temporary. That cycle is left out: `next_charge_date` moves to the next one, at the reminder or at the charge, so publishing again never charges without a reminder. Logged for an admin.
- **Voiding the token:** `DELETE /v2/customers/{id}/card-tokens/{tokenId}` (`204`). A `404` counts as already voided. Any other error is logged, and the subscription is still cancelled locally. Phase 4 adds the retry.
- **Run time:** both jobs run from a cron at 09:00 site time, so donors don't get messages at midnight.
- **Messages:** in the donor's language, stored in a new `language` field (`ar` / `en`) on `Recurring Donation`, taken from the dialog's language. Email always (it is required), and SMS too when there is a mobile number. The wording is a draft until the client approves it (go-live prerequisite).
- **Manage link:** reminders include `/recurring/<manage_token>` now. The page itself comes in phase 4, and nothing goes live before then.
- **Sending channels:** whether an outgoing Email Account and the SMS gateway (SMS Settings) are set up on the dev and production sites isn't known. They are tested at the end of all phases.

## Scope

- `RecurringDonation.due_date(n)` and `next_due_date_after(day)`: the anchored due dates. `on_charge_result` sets `next_charge_date` after each paid charge.
- New `afif/recurring.py`:
  - `charge_due_subscriptions()`: selects `Active` subscriptions with `next_charge_date <= today`. Per subscription: skip if a charge was created today, check the project, then `dibsy.charge_recurring` (row lock, at most one `Pending` charge). One error doesn't stop the batch.
  - `send_charge_reminders()`: 3 days before monthly and annual charges, 1 day before weekly ones (from Dibsy Settings). It tells the donor the amount and date and includes the manage link. `reminder_sent_for` makes sure it is sent once per charge date.
  - Receipt after each paid charge, queued after commit. Stopped notice when the project closes.
- `afif/dibsy.py` `void_card_token(subscription)`, reused by phase 4.
- `RecurringDonation.stop(reason)`: voids the token and cancels; reused by phase 4.
- Dibsy Settings: `reminder_days_monthly` (also annual, default 3), `reminder_days_weekly` (default 1).
- `create_donation(..., lang)` stores the donor's language on the subscription; the dialog sends it.

## Files

- `afif/recurring.py` (new), `afif/hooks.py`, `afif/dibsy.py`, `afif/donation_api.py`
- `afif/afif/doctype/recurring_donation/*`, `afif/afif/doctype/dibsy_settings/dibsy_settings.json`
- Message templates: `afif/templates/emails/recurring_*.html`, SMS texts in `afif/recurring.py`
- `frontend/src/components/donation/DonationDialog.vue` (sends `lang`)
- Tests: `afif/tests/test_recurring.py`, `recurring_donation/test_recurring_donation.py`, `afif/tests/test_dibsy.py`

## Tests

- Due dates for each cycle: Jan 31 monthly, Feb 29 annual, and weekly across month ends. No drift after 12 cycles.
- The next date after an on-time, late, early and first charge.
- Only due `Active` subscriptions are charged. Running the job twice on the same day charges once, also after a failed charge.
- A closed project stops the subscription and voids the token. An unpublished one is skipped and kept.
- One error doesn't block the others.
- Each reminder is sent once, on the right day, in the donor's language. A receipt is sent for a paid charge, not for a failed one.

## Done when

The tests pass. On the test environment, `bench execute afif.recurring.charge_due_subscriptions` charges a subscription due today and moves its date forward, and the reminder and receipt arrive (the sending channels are checked at the end of all phases).
