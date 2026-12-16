# Check aid dates before Sanadi, and show Sanadi's real reason

## Problem

When a Beneficiary Aid is approved, `new_aid_request` sends it to Sanadi without checking the dates. When Sanadi refuses it, the user sees Sanadi's generic `ms` text ("Reference to Exception in Error Code Number 3045 in File ErrorCodes"), which does not say what to fix.

Case: Ben-Aid-2774 (REQ6142, Sanadi request 53967), 16/12/2026.

| Try | approvalDate | aidStartPayDate | Sanadi |
|---|---|---|---|
| 10:01 | 2026-09-13 | 2026-09-13 | 3049: approval date before the request's creation date |
| 10:02 | 2026-09-13 | 2026-12-14 | 3049 |
| 10:02 to 10:04 | 2026-12-16 | 2026-12-14 | 3045: payment date before approval date |

The 13 Sep approval date was an old value. `set_approval_date` fills the date only when it is empty.

## Requirements

1. Any error that Sanadi returns shows its real reason in the user's language.
2. Afif blocks the approval, before it calls Sanadi, when:
   - the payment date is before the approval date (3045), or
   - the approval date is before the request's creation date in Sanadi (3049).
3. A One Time aid always sends `installmentsCount = 0` (3081).
4. The approval date stays a date that the team types. The date checks in requirement 2 block a wrong value.
5. New messages are in English and Arabic. Each rule has a unit test that fails without the fix.

## Decisions

- **Real reason:** show `eo.arName` when the user's language is Arabic, else `eo.enName`, followed by the Sanadi code `ec` in brackets. Fall back to `ms`, then to a generic message, when `eo` is missing.
- **Sanadi creation date (3049):** Afif does not store it today. The candidates were:
  - `request_date`: can be before the Sanadi date, so some 3049 errors get through.
  - `approved_for_aid_date`: not safe. Ben-Aid-2774 shows that a request can reach Sanadi after it was approved for aid in Afif.
  - A backfill from the Version log: only 266 of 1783 requests on staging have one.

  Decision: add a read-only `sanadi_creation_date` (Date) to Beneficiary Request. `new_subvention_request` sets it to the same date that it sends as `creationDate`. When it is empty (requests sent before this change), Afif skips the 3049 check, and Sanadi's real reason (decision 1) tells the user what to fix.
- **Date checks** run at the start of `new_aid_request`, before the Sanadi authentication call. They raise `SanadiAidDateError` (a `frappe.ValidationError`), so the aid keeps its current state. A missing approval or payment date is blocked with a clear message too, instead of the current crash in `strptime`.
- **Approval date:** unchanged. Users type it, it is mandatory in Under Processing, and `set_approval_date` fills today only when it is empty. A first version set it to today on approval and made it read-only. This was reverted, because the team enters this date by hand. Gap: for requests without a `sanadi_creation_date`, an old approval date still reaches Sanadi. Sanadi then refuses it with its real reason (3049), and nothing is saved.
- **Installments:** `installmentsCount` is `0` when `payment_periodicity` is `One Time`, else `nb_installements`.

## Files

- `afif/hooks_call.py`: `new_aid_request`, `new_subvention_request`, new `SanadiAidDateError`.
- `afif/afif/doctype/beneficiary_request/beneficiary_request.json`: `sanadi_creation_date`.
- `afif/translations/ar.csv`: Arabic messages.
- `afif/tests/test_sanadi_aid_approval.py`: tests.

## Phases

1. [Date checks, real reason, installments](phase-1-aid-dates.md)
