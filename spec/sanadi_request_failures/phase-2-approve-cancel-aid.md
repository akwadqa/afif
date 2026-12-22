# Phase 2: approve, cancel and the aid

## Goal

The Specialist's approve and reject, and the aid approval, block on a Sanadi failure or a missing
Sanadi id.

## Scope

- `update_subvention_request_status`: missing id guard (D7), `put_to_sanadi`, block on failure,
  only on the status change (D3).
- `new_aid_request`: missing id guard (D7), `get_sanadi_session`, `post_to_sanadi`, only on the
  status change, no crash on a non-JSON answer.

## Tests

1. Approve or cancel fails in Sanadi: blocked, status unchanged.
2. Approve a request without `request_id`: blocked with the clear message, no Sanadi call. Reject
   it: the status changes, no Sanadi call.
3. Saving an `Approved` request does not call Sanadi.
4. Approving an aid whose request has no `request_id`: clear message, no Sanadi call.
5. A non-JSON error answer on the aid call shows `HTTP <code>`, not a crash.
6. Saving an `Approved` aid does not send it again.

## Done when

New tests and the existing aid tests pass; committed; `progress.md` updated.
