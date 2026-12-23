from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.model.workflow import apply_workflow
from frappe.tests import IntegrationTestCase
from frappe.utils import CallbackManager, getdate, random_string, today

from afif.api.test_scholarship import (
    accept_registration,
    make_beneficiary_user,
    make_normal_education_request_data,
    make_registration,
)
from afif.api.test_scholarship_decision import (
    SANADI_BEN_ID,
    SANADI_REQUEST_ID,
    FakeSanadi,
    ScholarshipDecisionTestCase,
    make_response,
    make_supervisor_user,
    upload_declaration,
)
from afif.hooks_call import SanadiRequestError, keep_after_rollback, new_aid_request

SANADI_PASSWORD = "integration-password-value"
REQUEST_FIELDS = ("workflow_state", "request_id", "request_serial", "request_fullserial", "sanadi_creation_date")


class RecordingSanadi(FakeSanadi):
    """FakeSanadi that also answers PUT, keeps the URLs, and can give any answer per endpoint."""

    def __init__(self, failing_endpoint: str | None = None):
        super().__init__(failing_endpoint)
        self.urls: list[str] = []
        self.answers: dict[str, MagicMock] = {}
        self.errors: dict[str, Exception] = {}

    def post(self, url: str, **kwargs):
        self.urls.append(url)
        response = super().post(url, **kwargs)
        endpoint = self.endpoints[-1]
        if endpoint in self.errors:
            raise self.errors[endpoint]
        return self.answers.get(endpoint, response)

    put = post


class SanadiRequestTestCase(IntegrationTestCase):
    """A normal request of an accepted beneficiary, waiting for the Supervisor."""

    def setUp(self):
        self.sanadi = RecordingSanadi()
        self.start_patch(patch("afif.hooks_call.requests.post", side_effect=lambda *a, **k: self.sanadi.post(*a, **k)))
        self.start_patch(patch("afif.hooks_call.requests.put", side_effect=lambda *a, **k: self.sanadi.put(*a, **k)))
        sanadi_settings = ("https://sanadi.test/", "q", "u", SANADI_PASSWORD)
        self.start_patch(patch("afif.hooks_call.get_sanadi_integration_settings", return_value=sanadi_settings))
        self.addCleanup(frappe.set_user, "Administrator")

        user = make_beneficiary_user()
        frappe.set_user(user)
        self.registration = make_registration(is_scholarship=0)
        accept_registration(self.registration, user)
        frappe.db.set_value("Beneficiaries Registration", self.registration, "ben_id", "123")
        self.request = frappe.get_doc(make_normal_education_request_data()).insert().name
        frappe.set_user("Administrator")
        frappe.db.set_value("Beneficiary Request", self.request, "declaration", upload_declaration())

        self.supervisor = make_supervisor_user()
        self.specialist = make_user_with_role("Specialist")
        # Collects what keep_after_rollback queues, so the test decides when a rollback "happens".
        self.after_rollback = CallbackManager()
        self.start_patch(patch.object(frappe.local.db, "after_rollback", self.after_rollback))
        self.commit = self.start_patch(patch("afif.hooks_call.commit_without_dropping_callbacks"))

    def start_patch(self, patcher):
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def act(self, user: str, action: str):
        frappe.set_user(user)
        try:
            return apply_workflow(frappe.get_doc("Beneficiary Request", self.request), action)
        finally:
            frappe.set_user("Administrator")

    def act_and_fail(self, user: str, action: str, error=SanadiRequestError) -> str:
        """Run a failing action and undo it as the request handler would, without its callbacks."""
        frappe.db.savepoint("sanadi_action")
        with self.assertRaises(error) as raised:
            self.act(user, action)
        frappe.db.rollback(save_point="sanadi_action")
        return str(raised.exception)

    def get_request(self) -> frappe._dict:
        return frappe.db.get_value("Beneficiary Request", self.request, REQUEST_FIELDS, as_dict=True)

    def send_to_specialist(self):
        self.act(self.supervisor, "Approve")
        self.sanadi.calls.clear()


class TestSupervisorApproval(SanadiRequestTestCase):
    def test_a_failed_sanadi_step_blocks_the_approval_with_its_reason(self):
        steps = {
            "auth/integration/login": "authentication",
            "auth/validate-token": "token validation",
            "aids/subvention-request/search": "active request check",
            "aids/subvention-request": "request creation",
        }
        for endpoint, step in steps.items():
            with self.subTest(endpoint):
                self.sanadi.failing_endpoint = endpoint

                message = self.act_and_fail(self.supervisor, "Approve")

                self.assertIn(f"Sanadi could not complete {step}: Sanadi failure", message)
                request = self.get_request()
                self.assertEqual(request.workflow_state, "Pending Supervisor Approval")
                self.assertFalse(request.request_id)
                self.assertNotIn("aids/sanadi-attachment", self.sanadi.endpoints)

    def test_a_network_error_or_timeout_blocks_the_approval(self):
        for error in (requests.ConnectionError("connection refused"), requests.Timeout("read timed out")):
            with self.subTest(type(error).__name__):
                self.sanadi.errors["aids/subvention-request"] = error

                message = self.act_and_fail(self.supervisor, "Approve")

                self.assertIn("request creation", message)
                self.assertFalse(self.get_request().request_id)

    def test_every_sanadi_call_has_a_timeout(self):
        with patch("afif.hooks_call.requests.post", side_effect=self.sanadi.post) as post:
            self.act(self.supervisor, "Approve")

        self.assertTrue(all(call.kwargs.get("timeout") for call in post.call_args_list))

    def test_a_create_answer_without_an_id_blocks_the_approval(self):
        self.sanadi.answers["aids/subvention-request"] = make_response(200, {"rs": {}})

        message = self.act_and_fail(self.supervisor, "Approve")

        self.assertIn("Sanadi did not return the request id", message)
        self.assertFalse(self.get_request().request_id)

    def test_an_active_request_in_sanadi_blocks_the_approval(self):
        self.sanadi.answers["aids/subvention-request/search"] = make_response(200, {"count": 1})

        message = self.act_and_fail(self.supervisor, "Approve")

        self.assertIn("The beneficiary already has an active request.", message)
        self.assertNotIn("aids/subvention-request", self.sanadi.endpoints)

    def test_the_approval_works_once_the_problem_is_fixed(self):
        self.sanadi.failing_endpoint = "aids/subvention-request"
        self.act_and_fail(self.supervisor, "Approve")
        self.sanadi.failing_endpoint = None

        self.act(self.supervisor, "Approve")

        request = self.get_request()
        self.assertEqual(request.workflow_state, "Pending Specialist Approval")
        self.assertEqual(
            (request.request_id, request.request_serial, request.request_fullserial),
            (str(SANADI_REQUEST_ID), "1", "TEST-1"),
        )
        self.assertEqual(request.sanadi_creation_date, getdate(today()))
        self.assertIn("aids/sanadi-attachment", self.sanadi.endpoints)

    def test_saving_a_request_waiting_for_the_specialist_does_not_call_sanadi(self):
        self.send_to_specialist()
        # Even without a Sanadi id, as for the requests that reached this state in Nov 2026.
        frappe.db.set_value("Beneficiary Request", self.request, "request_id", None)

        frappe.get_doc("Beneficiary Request", self.request).save()

        self.assertEqual(self.sanadi.calls, [])

    def test_the_password_is_not_in_the_error_log(self):
        self.sanadi.failing_endpoint = "aids/subvention-request"

        with patch("frappe.log_error") as log_error:
            self.act_and_fail(self.supervisor, "Approve")

        self.assertTrue(log_error.called)
        self.assertNotIn(SANADI_PASSWORD, str(log_error.call_args_list))


class TestSpecialistDecision(SanadiRequestTestCase):
    def setUp(self):
        super().setUp()
        self.send_to_specialist()

    def test_the_decision_is_sent_to_sanadi_with_the_request_id(self):
        cases = {"Approve": ("approve", "Approved"), "Reject": ("cancel", "Rejected")}
        for action, (endpoint, state) in cases.items():
            with self.subTest(action):
                frappe.db.savepoint("specialist_decision")
                self.sanadi.calls.clear()

                self.act(self.specialist, action)

                self.assertEqual(self.get_request().workflow_state, state)
                body = self.sanadi.get_body(f"aids/subvention-request/{endpoint}")
                self.assertEqual(body["requestId"], str(SANADI_REQUEST_ID))
                frappe.db.rollback(save_point="specialist_decision")

    def test_a_failed_sanadi_call_blocks_the_decision(self):
        cases = {"Approve": "request approval", "Reject": "request cancellation"}
        for action, step in cases.items():
            with self.subTest(action):
                self.sanadi.failing_endpoint = f"aids/subvention-request/{'approve' if action == 'Approve' else 'cancel'}"

                message = self.act_and_fail(self.specialist, action)

                self.assertIn(f"Sanadi could not complete {step}", message)
                self.assertEqual(self.get_request().workflow_state, "Pending Specialist Approval")

    def test_approving_a_request_missing_in_sanadi_is_blocked_before_sanadi(self):
        frappe.db.set_value("Beneficiary Request", self.request, "request_id", None)

        message = self.act_and_fail(self.specialist, "Approve")

        self.assertIn("This request does not exist in Sanadi", message)
        self.assertEqual(self.sanadi.calls, [])

    def test_rejecting_a_request_missing_in_sanadi_does_not_call_sanadi(self):
        frappe.db.set_value("Beneficiary Request", self.request, "request_id", None)

        self.act(self.specialist, "Reject")

        self.assertEqual(self.get_request().workflow_state, "Rejected")
        self.assertEqual(self.sanadi.calls, [])

    def test_saving_an_approved_request_does_not_call_sanadi(self):
        self.act(self.specialist, "Approve")
        self.sanadi.calls.clear()

        frappe.get_doc("Beneficiary Request", self.request).save()

        self.assertEqual(self.sanadi.calls, [])


class TestAidApproval(SanadiRequestTestCase):
    def setUp(self):
        super().setUp()
        self.send_to_specialist()

    def make_aid(self, status_changed: bool = True) -> frappe._dict:
        return frappe._dict(
            workflow_state="Approved",
            beneficiary_request=self.request,
            doner_id="Doner",
            payment_periodicity="One Time",
            approval_date=today(),
            payment_date=today(),
            nb_installements=0,
            aid_amount=1000,
            suggested_amount=1000,
            disbursement_decision="Tuition fees",
            has_value_changed=lambda fieldname: status_changed,
        )

    def test_an_aid_of_a_request_missing_in_sanadi_is_blocked_before_sanadi(self):
        frappe.db.set_value("Beneficiary Request", self.request, "request_id", None)

        with self.assertRaises(SanadiRequestError) as raised:
            new_aid_request(self.make_aid(), "on_update")

        self.assertIn(f"The request {self.request} does not exist in Sanadi", str(raised.exception))
        self.assertEqual(self.sanadi.calls, [])

    def test_a_refusal_that_is_not_json_shows_the_http_status(self):
        not_json = MagicMock(status_code=502, json=MagicMock(side_effect=ValueError("not JSON")))
        self.sanadi.answers["aids/subvention-aid"] = not_json

        with self.assertRaises(SanadiRequestError) as raised:
            new_aid_request(self.make_aid(), "on_update")

        self.assertIn("Sanadi refused the aid: HTTP 502", str(raised.exception))

    def test_a_failed_login_blocks_the_aid(self):
        self.sanadi.failing_endpoint = "auth/integration/login"

        with self.assertRaises(SanadiRequestError) as raised:
            new_aid_request(self.make_aid(), "on_update")

        self.assertIn("Sanadi could not complete authentication", str(raised.exception))
        self.assertNotIn("aids/subvention-aid", self.sanadi.endpoints)

    def test_saving_an_approved_aid_does_not_send_it_again(self):
        new_aid_request(self.make_aid(status_changed=False), "on_update")

        self.assertEqual(self.sanadi.calls, [])


class TestSanadiIdKeptAfterRollback(SanadiRequestTestCase):
    def test_the_sanadi_id_is_kept_when_a_later_step_of_the_save_fails(self):
        later_failure = patch("afif.hooks_call.set_date_fields", side_effect=frappe.ValidationError("later step"))
        with later_failure:
            self.act_and_fail(self.supervisor, "Approve", frappe.ValidationError)

        self.after_rollback.run()

        request = self.get_request()
        self.assertEqual(request.workflow_state, "Pending Supervisor Approval")
        self.assertEqual(request.request_id, str(SANADI_REQUEST_ID))
        self.assertEqual(request.request_fullserial, "TEST-1")
        self.assertEqual(request.sanadi_creation_date, getdate(today()))
        self.commit.assert_called_once()

    def test_the_retry_does_not_create_the_request_in_sanadi_again(self):
        with patch("afif.hooks_call.set_date_fields", side_effect=frappe.ValidationError("later step")):
            self.act_and_fail(self.supervisor, "Approve", frappe.ValidationError)
        self.after_rollback.run()
        self.sanadi.calls.clear()

        self.act(self.supervisor, "Approve")

        self.assertEqual(self.get_request().workflow_state, "Pending Specialist Approval")
        self.assertNotIn("aids/subvention-request", self.sanadi.endpoints)
        self.assertNotIn("aids/subvention-request/search", self.sanadi.endpoints)

    def test_a_failed_declaration_upload_only_warns(self):
        self.sanadi.failing_endpoint = "aids/sanadi-attachment"
        frappe.local.message_log = []

        self.act(self.supervisor, "Approve")

        request = self.get_request()
        self.assertEqual(request.workflow_state, "Pending Specialist Approval")
        self.assertEqual(request.request_id, str(SANADI_REQUEST_ID))
        self.assertIn("its declaration could not be uploaded", str(frappe.local.message_log))

    def test_keep_after_rollback_writes_without_changing_modified(self):
        modified = frappe.db.get_value("Beneficiary Request", self.request, "modified")
        keep_after_rollback("Beneficiary Request", self.request, {"request_serial": "42"})

        self.after_rollback.run()

        values = frappe.db.get_value("Beneficiary Request", self.request, ["request_serial", "modified"], as_dict=True)
        self.assertEqual((values.request_serial, values.modified), ("42", modified))
        self.commit.assert_called_once()


class TestScholarshipBeneficiaryKeptAfterRollback(ScholarshipDecisionTestCase):
    def setUp(self):
        super().setUp()
        self.recording = RecordingSanadi()
        self.start_patch(patch("afif.hooks_call.requests.post", side_effect=self.recording.post))
        self.after_rollback = CallbackManager()
        self.start_patch(patch.object(frappe.local.db, "after_rollback", self.after_rollback))
        commit = patch("afif.hooks_call.commit_without_dropping_callbacks")
        commit.start()
        self.addCleanup(commit.stop)

    def test_a_failed_request_create_keeps_the_new_beneficiary_id(self):
        self.recording.failing_endpoint = "aids/subvention-request"
        frappe.db.savepoint("scholarship_approval")
        with self.assertRaises(SanadiRequestError):
            self.apply_request_action("Approve")
        frappe.db.rollback(save_point="scholarship_approval")

        self.after_rollback.run()

        self.assertEqual(self.get_registration_state(), "New Registration")
        self.assertEqual(
            frappe.db.get_value("Beneficiaries Registration", self.registration, "ben_id"), str(SANADI_BEN_ID)
        )
        self.assertEqual(self.get_request_state(), "Pending Supervisor Approval")

    def test_the_retry_updates_the_beneficiary_instead_of_creating_it(self):
        self.recording.failing_endpoint = "aids/subvention-request"
        frappe.db.savepoint("scholarship_approval")
        with self.assertRaises(SanadiRequestError):
            self.apply_request_action("Approve")
        frappe.db.rollback(save_point="scholarship_approval")
        self.after_rollback.run()
        self.recording.failing_endpoint = None
        self.recording.urls.clear()

        self.apply_request_action("Approve")

        self.assertEqual(self.get_registration_state(), "Accepted")
        self.assertEqual(self.get_request_state(), "Pending Specialist Approval")
        beneficiary_calls = [url for url in self.recording.urls if "/aids/beneficiary" in url]
        self.assertEqual(beneficiary_calls, ["https://sanadi.test/eservices/api/v2/sanadi/aids/beneficiary"])


def make_user_with_role(role: str) -> str:
    return (
        frappe.get_doc(
            {
                "doctype": "User",
                "email": f"{role.lower()}-{random_string(8).lower()}@example.com",
                "first_name": role,
                "send_welcome_email": 0,
                "roles": [{"role": role}],
            }
        )
        .insert(ignore_permissions=True)
        .name
    )
