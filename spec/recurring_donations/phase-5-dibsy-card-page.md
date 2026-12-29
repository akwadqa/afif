# Phase 5: Card entry on Dibsy's page only

Status: **on hold.** The check below ruled out option A. The dialog keeps the Dibsy.JS card fields, framed as Dibsy's, until Dibsy offers a way to save a card on its own page. No code written.

## Goal

Donors never enter card details in our dialog. For recurring donations too, they are sent to Dibsy's own payment page, as for one-off donations. This replaces the decision "Our own card form (Dibsy.JS)" in `plan.md`.

## Open question: does Dibsy's page save the card?

Automatic charges need a card token (`cardToken` is required for `sequenceType: recurring` with `creditcard`). The Dibsy docs say:

- Card tokens are **created through the Vault API**, and only listed and voided through the customer endpoints.
- A payment can carry a `customerId` and be `oneoff` (sample answer of "List customer payments").
- Nothing about a card entered on the hosted page being saved for the customer.

Calling the Vault API from our server is not an option: card numbers would pass through it.

**Check on the test account:**

1. Create a customer.
2. Create a payment with `method: creditcard` and that `customerId`, without `cardToken`: once as `oneoff`, once as `recurring`.
3. Pay on Dibsy's page with card `4242 4242 4242 4242`.
4. List the customer's card tokens.
5. If a token is listed, charge it on demand (`sequenceType: recurring`, `customerId`, `cardToken`).

The answer from Dibsy Customer Success is needed too, so that we don't depend on undocumented behavior.

**Result (2026-12-29, Dibsy test environment):**

- A `recurring` payment without `cardToken` is refused: `422 Card token is required` (`fieldName: cardToken`).
- A `oneoff` card payment with a `customerId` (`ct_Xv9if2Gel7P8vMhj96`, payment `pt_hvSJeXe2NcpvLK7wUi`) was paid on Dibsy's page and `succeeded`. The customer then had no card tokens (`count: 0`).
- So Dibsy's page doesn't save the card, and option A isn't possible. Still to ask Dibsy: do they offer or plan a hosted way to save a card for recurring charges?

## Option A: Dibsy's page saves the card

Charges stay automatic. Only the signup changes.

- `create_donation`: no `card_token`. It creates the subscription (`Pending Setup`) and the customer, then a payment with the `customerId`, and returns Dibsy's page URL.
- When that payment succeeds: read the customer's card tokens and store the token. There is one customer per subscription, so it can only be this card. The subscription becomes `Active` only once a token is stored. If none is listed, admins are alerted and the donor isn't told that later charges are automatic.
- Later charges, retries, reminders, cancellation and the step-up are unchanged.

## Option B: Dibsy's page doesn't save the card

Nothing can be charged automatically. On each due date the donor gets an email and SMS with a link, and pays on Dibsy's page.

- Kept: the subscription, cycles, reminders, the manage page and cancellation.
- Removed: card tokens, on-demand charges, **Charge now**, retries by failure code and card expiry warnings.
- To decide: how many unpaid cycles end the subscription, and the new consent and message wording.

## Both options

- Dialog: remove the card fields, and say that the donor continues to Dibsy's secure page. Name, email and consent stay.
- Delete `DibsyCardForm.vue` and `utils/dibsy.js`. `get_recurring_config` no longer returns a public key, and `is_recurring_enabled` no longer needs one.
- Files: `donation_api.py`, `dibsy.py`, `recurring_donation.py`, `dibsy_settings.py`, `DonationDialog.vue`, `translations.js`, and their tests.

## Tests

- The dialog shows no card fields and sends no card token.
- Signup returns Dibsy's page URL and creates the payment for the right customer.
- Option A: a paid first payment stores the token and activates the subscription; without a token it doesn't become `Active`.
- Option B: a due cycle sends one link, and paying it moves the due date by one cycle.

## Done when

The tests pass on a bench, and a signup and a second payment were made on the Dibsy test account without any card field on our site.
