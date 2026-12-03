from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase

from afif.api.test_scholarship import make_beneficiary_user, make_registration
from afif.api.test_scholarship_decision import SANADI_BEN_ID, SANADI_PROFILE, FakeSanadi
from afif.hooks_call import SanadiRegistrationError


class NotSavedSanadi(FakeSanadi):
    """Answers 200 to the beneficiary call, but not with SAVED."""

    def get_answer(self, endpoint: str) -> dict:
        if endpoint == "aids/beneficiary":
            return {"rs": {"first": "REJECTED", "second": None}}
        return super().get_answer(endpoint)


class AlreadyExistingSanadi(FakeSanadi):
    def get_answer(self, endpoint: str) -> dict:
        if endpoint == "aids/beneficiary":
            return {"sc": 200, "rs": {"first": "BENEIFICARY_ALREADY_EXISTING", "second": None}}
        return super().get_answer(endpoint)


class TestSanadiApprovalFailure(IntegrationTestCase):
    def setUp(self):
        self.sanadi = FakeSanadi()
        self.start_patch(patch("afif.hooks_call.requests.post", side_effect=self.sanadi.post))
        sanadi_settings = ("https://sanadi.test/", "q", "u", "p")
        self.start_patch(patch("afif.hooks_call.get_sanadi_integration_settings", return_value=sanadi_settings))
        self.addCleanup(frappe.set_user, "Administrator")

        frappe.set_user(make_beneficiary_user())
        self.registration = make_registration(0)
        frappe.db.set_value("Beneficiaries Registration", self.registration, SANADI_PROFILE)
        frappe.set_user("Administrator")

    def start_patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def approve(self):
        registration = frappe.get_doc("Beneficiaries Registration", self.registration)
        registration.workflow_state = registration.status = "Accepted"
        registration.save(ignore_permissions=True)

    def get_registration_values(self) -> dict:
        return frappe.db.get_value(
            "Beneficiaries Registration", self.registration, ["workflow_state", "status", "ben_id"], as_dict=True
        )

    def assert_approval_blocked(self, expected_reason: str) -> None:
        frappe.db.savepoint("approval")
        with self.assertRaises(SanadiRegistrationError) as raised:
            self.approve()
        # What the request handler does with the failed transaction.
        frappe.db.rollback(save_point="approval")

        self.assertIn(expected_reason, str(raised.exception))
        values = self.get_registration_values()
        self.assertEqual((values.workflow_state, values.status), ("New Registration", "New Registration"))
        self.assertFalse(values.ben_id)

    def test_a_failed_sanadi_step_blocks_the_approval_with_its_reason(self):
        for step in ("auth/integration/login", "auth/validate-token", "aids/beneficiary"):
            with self.subTest(step):
                self.sanadi.failing_endpoint = step
                self.assert_approval_blocked("Sanadi failure")

    def test_a_network_error_blocks_the_approval(self):
        with patch("afif.hooks_call.requests.post", side_effect=requests.ConnectionError("connection refused")):
            self.assert_approval_blocked("connection refused")

    def test_an_answer_without_saved_blocks_the_approval(self):
        sanadi = NotSavedSanadi()
        with patch("afif.hooks_call.requests.post", side_effect=sanadi.post):
            self.assert_approval_blocked("REJECTED")

    def test_a_known_sanadi_code_is_explained_in_plain_words(self):
        sanadi = AlreadyExistingSanadi()
        with patch("afif.hooks_call.requests.post", side_effect=sanadi.post):
            self.assert_approval_blocked("already exists in Sanadi")

    def test_the_approval_can_be_retried_after_the_problem_is_fixed(self):
        self.sanadi.failing_endpoint = "auth/integration/login"
        self.assert_approval_blocked("Sanadi failure")

        self.sanadi.failing_endpoint = None
        self.approve()

        values = self.get_registration_values()
        self.assertEqual((values.workflow_state, values.status), ("Accepted", "Accepted"))
        self.assertEqual(values.ben_id, str(SANADI_BEN_ID))

    def test_editing_an_accepted_registration_does_not_call_sanadi(self):
        self.approve()
        self.sanadi.calls.clear()
        self.sanadi.failing_endpoint = "auth/integration/login"

        registration = frappe.get_doc("Beneficiaries Registration", self.registration)
        registration.phone_number = "55000000"
        registration.save(ignore_permissions=True)

        self.assertEqual(self.sanadi.calls, [])
        self.assertEqual(self.get_registration_values().workflow_state, "Accepted")

    def test_approving_again_after_an_update_request_calls_sanadi(self):
        self.approve()
        frappe.db.set_value(
            "Beneficiaries Registration",
            self.registration,
            {"workflow_state": "Updated beneficiary", "status": "Updated beneficiary"},
        )
        self.sanadi.calls.clear()

        self.approve()

        self.assertIn("aids/beneficiary", self.sanadi.endpoints)
