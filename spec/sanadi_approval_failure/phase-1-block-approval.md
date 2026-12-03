# Phase 1: Block approval and keep the status

## Scope

- Raise `SanadiRegistrationError` for each Sanadi failure, with the reason in the message.
- Call Sanadi only when `workflow_state` changes to `Accepted`.
- Add the Arabic translations.

## Tests

- Authentication fails, token validation fails, beneficiary call fails, network error, no `SAVED` answer:
  each raises, and the message has the reason.
- A failed approval leaves the registration in its previous status, and a retry after the fix succeeds.
- Saving an already Accepted registration does not call Sanadi.
- Re-approval from `Updated beneficiary` calls Sanadi.

## Done when

- The new tests and the existing scholarship tests pass.
- The new tests fail on `master` (the bug is detected).
