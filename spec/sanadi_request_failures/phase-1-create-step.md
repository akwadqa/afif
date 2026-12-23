# Phase 1: shared helpers and the create step

## Goal

Approving a request from `Pending Supervisor Approval` to `Pending Specialist Approval` is blocked
when any Sanadi step of the check or the create fails. This is the tracer bullet: helpers,
hooks, message, translation and tests for one transition.

## Scope

- `SanadiRequestError`, `get_sanadi_session`, a timeout in `post_to_sanadi` (D1, D2).
- `validate_subvention_request` and `new_subvention_request` use them, run only on the status
  change (D3), and block on failure. The ignored commit is removed (D8).
- A create answer of 200 without `rs.id` blocks.
- Arabic messages.

## Tests (`afif/tests/test_sanadi_request_failure.py`, Sanadi faked)

1. Login, token validation, active-request search or create fails: blocked with the step and the
   reason; status and `request_id` unchanged.
2. A network error and a timeout block.
3. A create answer without an id blocks.
4. The approval works after the problem is fixed.
5. Saving a request already in `Pending Specialist Approval` does not call Sanadi.
6. A successful approval saves `request_id`, serial, full serial and `sanadi_creation_date`.
7. The password is not in the Error Log of a failure.

## Done when

New tests and `test_scholarship_decision`, `test_sanadi_aid_approval` pass on `afif.akwad.qa`;
committed; `progress.md` updated.
