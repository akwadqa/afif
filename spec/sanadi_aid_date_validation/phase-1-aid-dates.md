# Phase 1: Date checks, real reason, installments, approval date

## Scope

All of [plan.md](plan.md), in one phase. The changes are small and touch the same hook.

## Tests (`afif/tests/test_sanadi_aid_approval.py`)

Sanadi is faked, as in `test_sanadi_approval_failure.py`.

- Payment date before approval date: approval blocked, Sanadi not called, aid keeps its state.
- Approval date before `sanadi_creation_date`: approval blocked, Sanadi not called.
- No `sanadi_creation_date`: the 3049 check is skipped.
- Missing approval or payment date: blocked with a clear message.
- Sanadi returns an error with `eo`: the message shows `enName` (English) or `arName` (Arabic). Without `eo`, it shows `ms`.
- One Time aid with `nb_installements = 3`: Sanadi gets `installmentsCount = 0`.
- An old approval date is replaced by today when the aid is approved.
- Sending a request to Sanadi sets `sanadi_creation_date`.

Each test is checked to fail with the fix reverted.

## Done when

An aid with invalid dates is blocked in Afif with a clear Arabic or English message before any call to Sanadi, and any error that Sanadi still returns shows its real reason. Tests pass on `afif.akwad.qa`.
