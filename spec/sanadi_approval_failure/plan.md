# Block approval when the Sanadi call fails

## Problem

`create_new_beneficiary` (`on_update` of Beneficiaries Registration) calls Sanadi when the
registration is `Accepted`. If Sanadi fails (for example an authentication error), the hook only
logs the error. The registration is still saved as `Accepted` and the user sees nothing.

It also runs on every save of an Accepted registration, not only on the approval.

## Requirements

1. A Sanadi failure stops the approval. The registration keeps its current status.
2. The user gets a clear message: the approval failed, and why.
3. The user can retry the approval after the problem is fixed.
4. The message is available in English and Arabic.

## Decisions

- **One exception, `SanadiRegistrationError`** (a `frappe.ValidationError`). Frappe rolls back the
  whole request, so the status, role profile and acceptance date are not saved.
- **Every failure blocks:** authentication, token validation, the beneficiary call, a network
  error, and a 200 answer that does not return `SAVED`. The message includes Sanadi's reason, or
  the HTTP status when there is none.
- **Sanadi is called only when `workflow_state` changes to `Accepted`**
  (`has_value_changed`). Without this, a Sanadi outage would also block every edit of an
  already Accepted registration.
  - Covers the first approval, the scholarship cascade, and the re-approval after
    `Update Required` -> `Updated beneficiary` -> `Accepted`.
- **Unchanged:** the role-profile update and `registration_acceptance_date` still run on every save of an Accepted
  registration. `change_beneficiary_linked_account` relies on the role-profile update to give the
  new user the Accepted role. Resetting the acceptance date on edits is an existing problem and is out of scope.
- Retry needs no new code: the status did not change, so the same workflow action is available again.

## Files

- `afif/hooks_call.py`: `create_new_beneficiary`, new `SanadiRegistrationError`.
- `afif/translations/ar.csv`: Arabic messages.
- `afif/tests/test_sanadi_approval_failure.py`: tests.
- `afif/api/test_scholarship_decision.py`: the "authentication fails" case now raises `SanadiRegistrationError`.

## Phases

1. [Block approval and keep the status](phase-1-block-approval.md)
