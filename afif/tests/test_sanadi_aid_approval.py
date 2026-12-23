from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate, today

from afif.api.test_scholarship_decision import FakeSanadi, ScholarshipDecisionTestCase, make_response
from afif.hooks_call import SanadiAidDateError, new_aid_request

# The answer Sanadi gave on Ben-Aid-2774. The code is `ec` at the top level; inside `eo` it is `lookupKey`.
SANADI_ERROR_3045 = {
    "sc": 500,
    "ms": "Reference to Exception in Error Code Number 3045 in File ErrorCodes",
    "ec": 3045,
    "lm": None,
    "eo": {
        "arName": "تاريخ الصرف لا يمكن أن يكون قبل تاريخ الموافقة علي الطلب",
        "enName": "Payment date cannot be before approval date",
        "id": 2039,
        "fnId": None,
        "parent": None,
        "lookupKey": 3045,
    },
}


class RefusingSanadi(FakeSanadi):
    def __init__(self, answer: dict):
        super().__init__()
        self.answer = answer

    def post(self, url: str, **kwargs):
        response = super().post(url, **kwargs)
        if self.endpoints[-1] == "aids/subvention-aid":
            return make_response(400, self.answer)
        return response


class SanadiAidTestCase(ScholarshipDecisionTestCase):
    """A request that was sent to Sanadi today, ready for its aid."""

    def setUp(self):
        super().setUp()
        self.apply_request_action("Approve")
        self.sent_creation_date = self.sanadi.get_body("aids/subvention-request")["creationDate"]
        frappe.set_user("Administrator")
        self.sanadi.calls.clear()

    def make_aid(self, **values) -> frappe._dict:
        return frappe._dict(
            {
                "workflow_state": "Approved",
                "beneficiary_request": self.request,
                "doner_id": "Doner",
                "payment_periodicity": "One Time",
                "approval_date": today(),
                "payment_date": today(),
                "nb_installements": 0,
                "aid_amount": 7000,
                "suggested_amount": 7000,
                "disbursement_decision": "Tuition fees",
                # new_aid_request only sends an aid whose status just changed to Approved.
                "has_value_changed": lambda fieldname: True,
                **values,
            }
        )


class TestSanadiAidDates(SanadiAidTestCase):
    def assert_blocked_before_sanadi(self, aid: frappe._dict, expected_message: str) -> None:
        with self.assertRaises(SanadiAidDateError) as raised:
            new_aid_request(aid, "on_update")

        self.assertIn(expected_message, str(raised.exception))
        self.assertEqual(self.sanadi.calls, [])

    def test_sending_a_request_to_sanadi_stores_its_creation_date(self):
        stored_date = frappe.db.get_value("Beneficiary Request", self.request, "sanadi_creation_date")

        self.assertEqual(stored_date, getdate(self.sent_creation_date))

    def test_payment_date_before_approval_date_is_blocked_before_sanadi(self):
        aid = self.make_aid(payment_date=add_days(today(), -2))

        self.assert_blocked_before_sanadi(aid, "cannot be before the Approval Date")

    def test_approval_date_before_sanadi_creation_date_is_blocked_before_sanadi(self):
        aid = self.make_aid(approval_date=add_days(self.sent_creation_date, -1))

        self.assert_blocked_before_sanadi(aid, "cannot be before the date the request was created in Sanadi")

    def test_without_a_sanadi_creation_date_the_creation_check_is_skipped(self):
        frappe.db.set_value("Beneficiary Request", self.request, "sanadi_creation_date", None)
        old_date = add_days(today(), -90)

        new_aid_request(self.make_aid(approval_date=old_date, payment_date=old_date), "on_update")

        self.assertIn("aids/subvention-aid", self.sanadi.endpoints)

    def test_a_missing_date_is_blocked_before_sanadi(self):
        for fieldname in ("approval_date", "payment_date"):
            with self.subTest(fieldname):
                aid = self.make_aid(**{fieldname: None})

                self.assert_blocked_before_sanadi(aid, "Set the Approval Date and the Payment Date")

    def test_a_one_time_aid_sends_no_installments(self):
        new_aid_request(self.make_aid(nb_installements=3), "on_update")

        self.assertEqual(self.sanadi.get_body("aids/subvention-aid")["installmentsCount"], 0)

    def test_a_monthly_aid_sends_its_installments(self):
        new_aid_request(self.make_aid(payment_periodicity="Monthly", nb_installements=3), "on_update")

        self.assertEqual(self.sanadi.get_body("aids/subvention-aid")["installmentsCount"], 3)


class TestSanadiAidRefusalReason(SanadiAidTestCase):
    def refuse_with(self, answer: dict) -> str:
        sanadi = RefusingSanadi(answer)
        with patch("afif.hooks_call.requests.post", side_effect=sanadi.post):
            with self.assertRaises(frappe.ValidationError) as raised:
                new_aid_request(self.make_aid(), "on_update")
        return str(raised.exception)

    def test_refusal_shows_the_english_reason(self):
        message = self.refuse_with(SANADI_ERROR_3045)

        self.assertIn("Payment date cannot be before approval date (3045)", message)
        self.assertNotIn("Reference to Exception", message)

    def test_refusal_shows_the_arabic_reason_to_an_arabic_user(self):
        self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
        frappe.local.lang = "ar"

        message = self.refuse_with(SANADI_ERROR_3045)

        self.assertIn("تاريخ الصرف لا يمكن أن يكون قبل تاريخ الموافقة علي الطلب (3045)", message)

    def test_refusal_without_a_top_level_code_uses_the_lookup_key(self):
        answer = {key: value for key, value in SANADI_ERROR_3045.items() if key != "ec"}

        message = self.refuse_with(answer)

        self.assertIn("Payment date cannot be before approval date (3045)", message)

    def test_refusal_without_any_code_shows_the_reason_alone(self):
        answer = {"ms": SANADI_ERROR_3045["ms"], "eo": {"enName": "Payment date cannot be before approval date"}}

        message = self.refuse_with(answer)

        self.assertIn("Payment date cannot be before approval date", message)
        self.assertNotIn("(None)", message)

    def test_refusal_without_a_reason_object_falls_back_to_the_message(self):
        message = self.refuse_with({"ms": "Sanadi is down"})

        self.assertIn("Sanadi is down", message)

