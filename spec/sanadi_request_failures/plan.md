# Block the request workflow when a Sanadi call fails

## Problem

The Beneficiary Request hooks call Sanadi, but they only log a failure. The status changes anyway,
so a request can reach `Approved For Aid` without existing in Sanadi. Its aid then fails with a
server error (`int(None)` in `new_aid_request`). Seven requests reached that state in Nov 2026
(REQ6688, REQ6695, REQ6700, REQ6703, REQ6710, REQ6718, REQ6721). Their recovery is on hold and is
not part of this fix.

| Hook | When it runs today | Sanadi call | On failure today |
|---|---|---|---|
| `validate_subvention_request` (validate) | every save in `Pending Specialist Approval` without `request_id` | login, validate, active-request search | login or validate failure: ignored |
| `new_subvention_request` (on_update) | same | login, validate, create, declaration upload | logged only |
| `update_subvention_request_status` (on_update) | every save in `Approved` or `Rejected` | login, validate, approve or cancel | logged only; sends `requestId: null` when the id is missing |
| `new_aid_request` (Beneficiary Aid on_update) | every save in `Approved` | login, validate, aid | blocks, but crashes when the request has no id, or when Sanadi's answer is not JSON |

Other weak points:
- `requests` calls have no timeout. A slow Sanadi holds a web worker until it is killed.
- The password is a local variable of the hooks. Frappe writes the locals of an uncaught
  exception to Error Log, so the 21 Dec crashes stored it there.
- `new_subvention_request` calls `frappe.db.commit()`, which Frappe ignores inside a hook.

## Requirements

1. A failed Sanadi step blocks the status change and shows Sanadi's reason, in English and Arabic.
   The request keeps its status, and the user can retry once the problem is fixed. This covers the
   transitions to `Pending Specialist Approval` (check and create), `Approved` (approve) and
   `Rejected` (cancel).
2. Sanadi is called only when the status changes, not on every save.
3. A request created in Sanadi is never lost in Afif. If the rest of the save fails after Sanadi
   created it, Afif keeps its id, and the retry does not create it again. The same holds for the
   beneficiary id in the scholarship cascade.
4. A failed declaration upload does not block. Sanadi already has the request, so blocking would
   only lose its id. The user sees a warning, and Error Log has the reason.
5. Approving a request without a Sanadi id, or approving an aid whose request has no Sanadi id, is
   blocked with a clear message, before any Sanadi call. Rejecting such a request goes on without a
   Sanadi call: there is nothing to cancel in Sanadi.
6. Network errors and timeouts block like any other failure, and no web worker hangs.
7. Credentials are not in a traceback.
8. Every rule has a test that fails without the fix.

## Decisions

- **D1. Same pattern as fix #8 (`spec/sanadi_approval_failure`).** One exception,
  `SanadiRequestError` (a `frappe.ValidationError`), raised through a `throw_sanadi_error`-like
  helper with the step and Sanadi's reason (`get_sanadi_failure_reason`). Frappe rolls back the
  save, so the status does not change.
- **D2. Shared helpers.**
  - `get_sanadi_session(step)` logs in and validates the token, and returns the base URL and the
    token. The password only lives inside it, so a later exception does not show it.
  - `post_to_sanadi` gets a timeout. A new `put_to_sanadi` is used for approve and cancel.
  - The four request and aid hooks use them. `create_new_beneficiary` is unchanged except for D5.
- **D3. Only on a status change.** Each hook returns early unless `has_value_changed("workflow_state")`.
  A `Review` that brings a request back still calls Sanadi again when it is approved again.
- **D4. Keep the Sanadi id after a rollback.** After the create, the id, serial, full serial and
  `sanadi_creation_date` are set on the request. A `frappe.db.after_rollback` callback writes them
  again and commits, so a failure later in the same save keeps them. On the retry
  `request_id` is set, so the check and the create are skipped. The callback commits with a plain
  SQL `commit`: `frappe.db.commit()` would clear the other after-rollback callbacks that Frappe
  queued (for example the clean-up of uploaded files).
- **D5. The scholarship cascade keeps the beneficiary id the same way.** `create_new_beneficiary`
  registers the same callback for `ben_id`. On the retry the registration takes its existing
  update path (`aids/beneficiary` without `with-check`), so Sanadi does not answer
  `BENEIFICARY_ALREADY_EXISTING`.
- **D6. Declaration upload:** on failure, an orange `msgprint` says that the request was created
  in Sanadi without the declaration, and that it must be uploaded in the Sanadi portal.
- **D7. Missing id guard.** `update_subvention_request_status` and `new_aid_request` check
  `request_id` first. Approving stops with "This request does not exist in Sanadi, so it cannot be
  approved. Contact the system administrator." Rejecting goes on without calling Sanadi, so a
  request that is not in Sanadi (such as REQ6721) can still be rejected.
- **D8. The ignored `frappe.db.commit()` in `new_subvention_request` is removed.**
- **D9. Failures are logged with `defer_insert=True`.** A log inserted in the failed save would be
  rolled back with it. The log holds the step and Sanadi's reason only, never the request body or
  the credentials. The debug logs of the successful login (which held the token) are removed.
- **D10. Timeout** `(10, 30)` seconds (connect, read) on every Sanadi call, well below the web
  server's 120 s.

## Known limits

- A timeout after Sanadi received the create can leave a request in Sanadi that Afif does not know.
  The retry then creates a second one, or the active-request check stops it. Rare; the reason is
  shown.
- Sanadi may refuse to approve or cancel a request twice, after a `Review` loop (8 requests in
  2026). The approval is then blocked with Sanadi's reason. See OQ1.

## Out of scope

- The recovery of the 7 requests (stash `on hold: recovery spec for the 7 requests missing in Sanadi`).
- `verify=False` on Sanadi calls, the debug `frappe.log_error` calls, and an aid sent twice
  after a `Review` of an Approved aid.

## Affected

- `afif/hooks_call.py`: the four hooks, `post_to_sanadi`, new `put_to_sanadi`,
  `get_sanadi_session`, `SanadiRequestError`, `create_new_beneficiary` (D5 only).
- `afif/translations/ar.csv`.
- New `afif/tests/test_sanadi_request_failure.py`. `afif/api/test_scholarship_decision.py` and
  `afif/tests/test_sanadi_aid_approval.py` may need their fakes updated.
- No DocType, workflow or patch change. Production needs `bench restart` after the deploy.

## Open questions

- **OQ1.** Approving again after a `Review`: block on Sanadi's refusal (implemented), or first ask
  Sanadi for the request's status and skip the call when it is already approved? Left for the
  review.
- **OQ2.** Decided: the fix is tested with Sanadi faked only. The Sanadi integration of the dev site
  was disabled by the team (21/12/2026).

## Phases

1. [Shared helpers and the create step](phase-1-create-step.md)
2. [Approve, cancel and the aid](phase-2-approve-cancel-aid.md)
3. [Keep the ids after a rollback, declaration warning](phase-3-keep-ids.md)
4. [Release and deploy](phase-4-release.md)

Progress: [progress.md](progress.md)
