import frappe
from frappe import _
import re
import requests
import json
from datetime import datetime, timedelta, timezone
from frappe.utils import formatdate, getdate, now_datetime, today
from frappe.utils.file_manager import get_file_path
from dateutil.relativedelta import relativedelta
# from frappe.utils.background_jobs import enqueue

def get_home_page(user):
    if user == "Guest":
        return "signin"
    if frappe.db.get_value("User", user, "user_type") == "Website User":
        return "beneficiary-profile"
    return None


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_password(new_password, logout_all_sessions=0, key=None, old_password=None):
    from frappe.core.doctype.user.user import update_password as _update_password
    from frappe.utils.data import sha256_hash

    # The native call consumes the page cached by sign_up (e.g. /scholarship), so read it first.
    user = key and frappe.db.get_value("User", {"reset_password_key": sha256_hash(key)})
    signup_redirect = user and frappe.cache.hget("redirect_after_login", user)

    redirect_url = _update_password(
        new_password=new_password,
        logout_all_sessions=logout_all_sessions,
        key=key,
        old_password=old_password,
    )

    # Invalid/expired reset key: native call already set a 410 response
    # and returned an error message instead of a redirect url.
    if frappe.local.response.get("http_status_code") == 410:
        return redirect_url

    if frappe.session.data.user_type == "Website User":
        return signup_redirect or get_home_page(frappe.session.user)

    return redirect_url


def get_sanadi_integration_settings():
    if frappe.db.exists("Sanadi Integration Settings", {"user": frappe.session.user}):
        sanadi_integration_settings = frappe.get_doc("Sanadi Integration Settings", {"user": frappe.session.user})

        BASE_URL = sanadi_integration_settings.base_url
        QID = sanadi_integration_settings.qid
        USER_NAME = sanadi_integration_settings.usr_name
        PASSWORD = sanadi_integration_settings.pwd

        return BASE_URL, QID, USER_NAME, PASSWORD
    
    else:
        frappe.throw("Sanadi Integration Settings not available for current user.")


class SanadiRegistrationError(frappe.ValidationError):
    pass


SANADI_ERROR_MESSAGES = {
    "BENEIFICARY_ALREADY_EXISTING": "A beneficiary with the same ID number already exists in Sanadi.",
}


def throw_sanadi_error(step, reason):
    frappe.throw(
        _("The approval failed. Sanadi could not complete {0}: {1} The registration was not approved and keeps its current status. Once the problem is fixed, approve it again.").format(
            _(step), frappe.utils.escape_html(str(reason))
        ),
        SanadiRegistrationError,
        title=_("Sanadi Registration Failed"),
    )


def get_sanadi_failure_reason(response):
    try:
        body = response.json()
    except ValueError:
        body = None

    if isinstance(body, dict):
        result = body.get("rs")
        code = result.get("first") if isinstance(result, dict) else None
        if isinstance(code, str) and code in SANADI_ERROR_MESSAGES:
            return f"{_(SANADI_ERROR_MESSAGES[code])} ({code})"

        error = body.get("eo")
        if isinstance(error, dict):
            name = error.get("arName") if frappe.local.lang == "ar" else error.get("enName")
            if name:
                error_code = body.get("ec") or error.get("lookupKey")
                return f"{name} ({error_code})" if error_code else name

        reason = body.get("ms") or body.get("message") or body.get("error") or code
        if reason:
            return reason
        if body:
            return str(body)[:300]

    return f"HTTP {response.status_code}"


def post_to_sanadi(step, **kwargs):
    try:
        return requests.post(verify=False, **kwargs)
    except requests.RequestException as e:
        throw_sanadi_error(step, e)


def set_new_user_role_and_lang(doc, method):
    if doc.name != "Administrator":
        doc.role_profile_name = "Beneficiary New Registration"
        if frappe.local.lang:
            doc.language = frappe.local.lang
        doc.save(ignore_permissions=True)


# @frappe.whitelist(allow_guest=True)
# def add_beneficiary(full_name, email, phone_number, personal_id):
#     beneficiary_doc = frappe.get_doc(dict(
#         doctype = 'Beneficiaries',
#         full_name = full_name,
#         email = email,
#         phone_number = phone_number,
#         personal_id = personal_id
#     ))
#     beneficiary_doc.insert(ignore_permissions=True, ignore_mandatory=True)

# def create_user(doc, method):
#     frappe.log_error("create user")
#     if not frappe.db.exists("User", doc.email):
#         from frappe.utils.password import update_password
#         time_zone = frappe.db.get_single_value('System Settings', 'time_zone')
#         user_doc = frappe.get_doc(dict(
#             doctype = 'User',
#             first_name = doc.en_name,
#             email = doc.email,
#             username = doc.email,
#             phone = doc.phone_number,
#             time_zone = time_zone,
#             send_welcome_email = 0,
#             user_type="Website User",
#             roles=[{"doctype": "Has Role", "role": "Beneficiary"}]
#         )).insert(ignore_permissions=True)

#         update_password(user_doc.name, doc.ben_primary_idnumber)

#         doc.user = user_doc.name
#     else:
#         doc.user = doc.email
#     doc.save(ignore_permissions=True)


def link_user(doc, method):
    frappe.log_error("link user")
    if not doc.user:
        doc.user = frappe.session.user
        doc.save(ignore_permissions=True)


# def enqueue_create_new_beneficiary(doc, method):
#     if doc.workflow_state == "Accepted":
#         enqueue("afif.hooks_call.create_new_beneficiary", doc=doc)


def get_missing_required_attachments(doc):
    # A scholarship applicant uploads their documents with each scholarship request instead, until
    # "Update Required" asks them for the normal registration documents.
    if doc.is_scholarship and not doc.last_required_update_date:
        return []

    is_married = doc.marital_status == "Married"
    is_divorced = doc.marital_status == "Divorced"
    is_widowed = doc.marital_status == "Widowed"
    is_residence = doc.visa_type == "Residence"
    family_residence = doc.family_visa_type == "Residence"
    children_above_eighteen = doc.children_above_eighteen == "Yes"
    not_working = doc.currently_working == "No"

    required = {
        "qid": True,
        "passport": True,
        "wife_id": is_married,
        "wife_passport": is_married,
        "children_identification": doc.have_children == "Yes",
        "rent_contract": doc.housing_type == "Rental",
        "property_deed": doc.housing_type == "Private Ownership",
        "bank_statement": is_residence,
        "wife_bank_statement": is_married and family_residence,
        "wife_credit_certificate": is_married and family_residence,
        "beneficiary_credit_certificate": is_residence,
        "children_bank_statement": family_residence and children_above_eighteen,
        "children_credit_information": family_residence and children_above_eighteen,
        "social_security_certificate": doc.ben_nationality == "Qatar" and not_working,
        "partner_work_certificate": doc.partner_working == "Yes",
        "employment_certificate": doc.currently_working == "Yes",
        "vehicle_certificate": is_residence,
        "iban_picture": is_residence,
        "children_schooling_proof": doc.children_in_school == "Yes",
        "special_needs_certificate": doc.children_special_needs == "Yes",
        "termination_letter": not_working and doc.worked_before == "Yes",
        "nonmarriage_proof": is_divorced or is_widowed,
        "divorce_paper": is_divorced,
        "partner_death_certificate": is_widowed,
        "copy_of_court_judgment": doc.bank_loans == "Yes" and doc.court_tried == "Yes",
        "id_coresidents": doc.coresidence == "Yes",
        "id_sponsored": doc.visa_dependent == "Yes",
        "metrash_adress": True,
    }
    return [field for field, needed in required.items() if needed and not doc.get(field)]


def is_registration_complete(doc):
    return (
        not get_missing_required_attachments(doc)
        and doc.documents_confirmation
        and doc.verification_consent
        and doc.cancellation_right
    )


# set status to Updated
def updated_status(doc, method):
    if doc.is_new():
        return
    status = frappe.db.get_value("Beneficiaries Registration", doc.name, "status")

    if doc.workflow_state == "Not Accepted" and status == "Not Accepted" and (doc.current_step or 0) >= 5:
        if is_registration_complete(doc):
            doc.status = "Updated"
            doc.workflow_state = "Updated"
    elif doc.workflow_state == "Update Required" and status == "Update Required":
 
        if is_registration_complete(doc):
            doc.status = "Updated beneficiary"
            doc.workflow_state = "Updated beneficiary"
    # # Not Accepted exception
    # query = f""" select workflow_state from `tabBeneficiaries Registration` where name="{doc.name}" """
    # workflow_state = frappe.db.sql(query)
    # if workflow_state:
    #     workflow_state = workflow_state[0][0]
    #     if doc.workflow_state == "Not Accepted" and workflow_state != "Not Accepted":
    #         query = f"""update `tabBeneficiaries Registration` set `show_create_rejection_note_button`=1
    #             where name="{doc.name}" """
    #         frappe.db.sql(query)
    #         frappe.db.commit()
    #         frappe.throw("In order to Reject, please create and submit a Rejection Note.")


    # if doc.workflow_state == "Not Accepted":
    #     # doc.workflow_state = "Updated"
        # query = f"""update `tabBeneficiaries Registration` set `workflow_state`="Updated"
        #             where name="{doc.name}" """
        # frappe.db.sql(query)
        # frappe.db.commit()
        # doc.reload()

 
    # # Not Accepted exception
    # query = f""" select workflow_state from `tabBeneficiaries Registration` where name="{doc.name}" """
    # workflow_state = frappe.db.sql(query)
    # if workflow_state:
    #     workflow_state = workflow_state[0][0]
    #     if workflow_state == "Rejected Without Note":
    #         frappe.throw("In order to Reject, please create and submit a Rejection Note.")


# # set workflow_state and status to Not Accepted when Rejection Note is submitted
# def update_workflow_state(doc, method):
#     query = f"""update `tabBeneficiaries Registration` set `workflow_state`="Not Accepted", `status`="Not Accepted"
#                 where name="{doc.beneficiaries_rejection}" """
#     frappe.db.sql(query)
#     frappe.db.commit()

#     ben_reg_doc = frappe.get_doc("Beneficiaries Registration", doc.beneficiaries_rejection)
#     ben_reg_doc.reload()

#     # update role to Beneficiary Not Accepted
#     frappe.log_error("update role - Not Accepted")
#     if doc.user != "Administrator":
#         user_doc = frappe.get_doc("User", doc.user)
#         user_doc.role_profile_name = "Beneficiary Not Accepted"
#         user_doc.save(ignore_permissions=True)


def rejection_note(doc, method):
    if doc.workflow_state == "Not Accepted" and not doc.custom_notes:
        frappe.throw("The field 'Notes' must be filled in to reject the registration.")


class DuplicatePersonalIDError(frappe.ValidationError):
    pass


def validate_unique_personal_id(doc, method):
    # checked before the DB unique constraint so Frappe's generic "{0} must be unique" is never shown
    if doc.ben_primary_idnumber and frappe.db.exists(
        "Beneficiaries Registration",
        {"ben_primary_idnumber": doc.ben_primary_idnumber, "name": ["!=", doc.name]},
    ):
        if (frappe.local.lang or "").startswith("ar"):
            msg = "رقم البطاقة الشخصية مسجل مسبقًا. يرجى تسجيل الدخول باستخدام الحساب المسجل مسبقًا."
        else:
            msg = "This Personal ID is already registered. Please sign in to the existing account."
        frappe.throw(msg, DuplicatePersonalIDError)


def validate_passport_number(doc, method):
    if doc.passport_number and not re.match(r"^[A-Za-z0-9]{1,12}$", doc.passport_number):
        frappe.throw("Passport Number must be at most 12 letters and/or digits.")
    doc.ben_sec_idnumber = doc.passport_number


def create_new_beneficiary(doc, method):
    if doc.workflow_state == "Accepted":
        # if doc.custom_notes:
        #     frappe.throw("The field 'Notes' must be empty to accept the registration.")
        # frappe.sendmail(
        #     recipients=doc.email,
        #     subject="AFIF - Beneficiary Registration",
        #     message="Status - Accepted"
        # )

        # update role to Beneficiary Accepted
        if doc.user != "Administrator":
            # user_doc = frappe.get_doc("User", doc.user)
            # user_doc.role_profile_name = "Beneficiary Accepted"
            # user_doc.save(ignore_permissions=True)

            user_doc = frappe.get_doc("User", doc.user)
            user_doc.role_profiles = []
            user_doc.save(ignore_permissions=True)
            user_doc.reload()
            user_doc.append("role_profiles", {"role_profile": "Beneficiary Accepted"})
            user_doc.save(ignore_permissions=True)

        # set registration_acceptance_date
        frappe.db.set_value("Beneficiaries Registration", doc.name, "registration_acceptance_date", now_datetime())

        # Editing an Accepted registration must not call Sanadi again, or fail when Sanadi is down.
        if not doc.has_value_changed("workflow_state"):
            return

        # Get Sanadi Integration Settings
        BASE_URL, QID, USER_NAME, PASSWORD = get_sanadi_integration_settings()

        # Authentication
        url = f"{BASE_URL}eservices/api/v2/sanadi/auth/integration/login"
        headers = {
            "Content-Type": "application/json"
        }
        body = {
            "userName": USER_NAME,
            "userPassword": PASSWORD,
            "qId": QID,
            "lang": "EN"
        }

        response_auth = post_to_sanadi("authentication", url=url, data=json.dumps(body), headers=headers)

        if response_auth.status_code == 200:
            msg = f"Authentication response success: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

            token = (response_auth.json().get("rs") or {}).get("token")
            if not token:
                throw_sanadi_error("authentication", _("Sanadi did not return a token"))

            # Validate Token
            url = f"{BASE_URL}eservices/api/v2/sanadi/auth/validate-token"
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": token
            }

            response_val = post_to_sanadi("token validation", url=url, headers=headers)

            if response_val.status_code == 200:
                msg = f"Validate response success: {response_val.json()}"
                frappe.log_error("validate response", msg)

                # Create new beneficiary
                url = f"{BASE_URL}eservices/api/v2/sanadi/aids/beneficiary?with-check=false"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": token
                }

                nationality = frappe.get_value("Country", doc.ben_nationality, "sanadi_code")
                residence_country = frappe.get_value("Country", doc.ben_sec_gulf_country, "sanadi_code")
                ben_primary_idtype = get_idtype(doc.ben_primary_idtype)
                gender = get_gender(doc)
                education_level = get_education_level(doc)
                if doc.visa_type != "Visit":
                    occupation_status = get_occupation_status(doc)
                else:
                    occupation_status = 0
                marital_status = get_marital_status(doc)
                if doc.requestor_idtype:
                    requestor_idtype = get_idtype(doc.requestor_idtype)
                else:
                    requestor_idtype = None
                if doc.ben_sec_idtype:
                    ben_sec_idtype = get_idtype(doc.ben_sec_idtype)
                else:
                    ben_sec_idtype = None
                if doc.requestor_nationality:
                    requestor_nationality = frappe.get_value("Country", doc.requestor_nationality, "sanadi_code")
                else:
                    requestor_nationality = None
                if doc.ben_sec_nationality:
                    ben_sec_nationality = frappe.get_value("Country", doc.ben_sec_nationality, "sanadi_code")
                else:
                    ben_sec_nationality = None
                ben_requestor_relationtype =  get_ben_requestor_relationtype(doc)
                residence_city = get_residence_city(doc)

                beneficiary_obligation_set = get_beneficiary_obligation_set(doc)
                beneficiary_income_set = get_beneficiary_income_set(doc)


                # Get the current date and time in the UTC timezone
                now = datetime.now()
                # Format the date and time as a string in the desired format
                formatted_date_time = now.strftime("%Y-%m-%dT%H:%M:%S.%f%z")

                body = {
                    "arName": doc.ar_name,
                    "enName": doc.en_name,
                    "beneficiaryObligationSet": beneficiary_obligation_set,
                    "beneficiaryIncomeSet": beneficiary_income_set,
                    "benNationality": nationality,
                    "benPrimaryIdType": ben_primary_idtype,
                    "benPrimaryIdNumber": doc.ben_primary_idnumber,
                    "benPrimaryIdNationality": 1 if ben_primary_idtype in [1, 4] else nationality,
                    "benSecIdType": ben_sec_idtype,
                    "benSecIdNationality": ben_sec_nationality,
                    "benSecIdNumber": doc.ben_sec_idnumber,
                    "gender": gender,
                    "dateOfBirth": str(doc.date_of_birth),
                    "educationLevel": education_level,
                    "phoneNumber1": doc.phone_number,
                    "residenceCity": residence_city,
                    "residenceCountry": int(residence_country) if residence_country else None,
                    "zone": doc.zone,
                    "buildingName": doc.building_name,
                    "unit": doc.unit,
                    "occuption": doc.occupation if doc.occupation else None,
                    "occuptionStatus": occupation_status,
                    "employeer": doc.employer_name if doc.employer_name else "None",
                    "streetName": doc.street_name,
                    "addressDescription": doc.adress,
                    "employeerAddress": doc.employer_address,
                    "employeerMobileNumber": None,
                    "employeerEmail": None,
                    "govEmploymentStatus": None,
                    "govEmploymentType": None,
                    "govEmploymentTypeInfo": None,
                    "govOccupationName": None,
                    "govEmploymentStartDate": None,
                    "govEmployementEndDate": None,
                    "maritalStatus": marital_status,
                    "benWivesCount": None,
                    "benDependentsCount": doc.ben_dependent_count,
                    "familyCount": doc.family_size,
                    "benRequestorRelationType": ben_requestor_relationtype,
                    "requestorName": doc.requestor_name,
                    "requestorIdType": requestor_idtype,
                    "requestorIdNumber": doc.requestor_idnumber,
                    "requestorIdNationality": requestor_nationality,
                    "requestorPhoneNumber": doc.requestor_number,
                    "statusDateModified": formatted_date_time
                }

                if doc.ben_id:
                    doc.ben_id = None
                    url = f"{BASE_URL}eservices/api/v2/sanadi/aids/beneficiary"
                    # body.update({"id": None})
                
                response_ben = post_to_sanadi("beneficiary registration", url=url, headers=headers, data=json.dumps(body))
                
                if response_ben.status_code == 200:
                    msg = f"Beneficiary response success: {response_ben.json()}"

                    if response_ben.json().get('rs', {}).get('first') != 'SAVED':
                        throw_sanadi_error("beneficiary registration", get_sanadi_failure_reason(response_ben))

                    ben_id = response_ben.json().get('rs').get('second').get('id')
                    # No commit here: a scholarship approval accepts the registration and approves its
                    # request in one transaction, so a later failure must roll both back.
                    frappe.db.set_value("Beneficiaries Registration", doc.name, "ben_id", ben_id)

                else:
                    reason = get_sanadi_failure_reason(response_ben)
                    frappe.log_error("beneficiary response", f"Beneficiary response fail: {reason}")
                    throw_sanadi_error("beneficiary registration", reason)
                
            else:
                reason = get_sanadi_failure_reason(response_val)
                frappe.log_error("validate response", f"Validate response fail: {reason}")
                throw_sanadi_error("token validation", reason)

        else:
            reason = get_sanadi_failure_reason(response_auth)
            frappe.log_error("authentication response", f"Authentication response fail: {reason}")
            throw_sanadi_error("authentication", reason)
    
    
    elif doc.workflow_state == "Not Accepted":
        # update role to Beneficiary Not Accepted
        frappe.log_error("update role - Not Accepted")
        if doc.user != "Administrator":
            # user_doc = frappe.get_doc("User", doc.user)
            # user_doc.role_profile_name = "Beneficiary Not Accepted"
            # user_doc.save(ignore_permissions=True)

            user_doc = frappe.get_doc("User", doc.user)
            user_doc.role_profiles = []
            user_doc.save(ignore_permissions=True)
            user_doc.reload()
            user_doc.append("role_profiles", {"role_profile": "Beneficiary Not Accepted"})
            user_doc.save(ignore_permissions=True)

    elif doc.workflow_state == "New Registration":
        # update role to Beneficiary Submitted
        frappe.log_error("update role")
        if doc.user != "Administrator":

            # user_doc = frappe.get_doc("User", doc.user)
            # user_doc.role_profile_name = "Beneficiary New Registration"
            # user_doc.save(ignore_permissions=True)

            user_doc = frappe.get_doc("User", doc.user)
            user_doc.role_profiles = []
            user_doc.save(ignore_permissions=True)
            user_doc.reload()
            user_doc.append("role_profiles", {"role_profile": "Beneficiary New Registration"})
            user_doc.save(ignore_permissions=True)
        
    elif doc.workflow_state == "Updated":
        # update role to Beneficiary Updated
        frappe.log_error("update role")
        if doc.user != "Administrator":
            # user_doc = frappe.get_doc("User", doc.user)
            # user_doc.role_profile_name = "Beneficiary Updated"
            # user_doc.save(ignore_permissions=True)

            user_doc = frappe.get_doc("User", doc.user)
            user_doc.role_profiles = []
            user_doc.save(ignore_permissions=True)
            user_doc.reload()
            user_doc.append("role_profiles", {"role_profile": "Beneficiary Updated"})
            user_doc.save(ignore_permissions=True)

    # elif doc.workflow_state == "Not Accepted" and doc.rejection_note:
    #     message = f"Dear {doc.en_name},<br><br>\
    #         Id: {doc.ben_primary_idnumber}<br><br>\
    #         {doc.name}<br><br>\
    #         Registration: {doc.workflow_state}<br><br>\
    #         Kindly follow the bellow instructions and resubmit your registration:<br><br>\
    #         {doc.rejection_note}<br><br>\
    #         Kindly,<br><br>\
    #         Afif Support Team"

    #     frappe.sendmail(
    #         recipients=doc.email,
    #         subject="AFIF - Beneficiary Registration",
    #         message=message
    #     )


def get_idtype(doc):
    if doc == "Qatari Id":
        idtype = 1
    elif doc == "Passport":
        idtype = 3
    elif doc == "GCC Id":
        idtype = 2
    elif doc == "Visa Number":
        idtype = 4
    else:
        idtype = None
    
    return idtype


def get_gender(doc):
    if doc.gender == "Male":
        gender = 1
    elif doc.gender == "Female":
        gender = 2

    return gender       
    

def get_education_level(doc):
    if doc.education_level == "Ignorant":
        education_level = 1
    elif doc.education_level == "Primary School Graduate":
        education_level = 2
    elif doc.education_level == "Industrial School":
        education_level = 6
    elif doc.education_level == "Secondary School Graduate":
        education_level = 3
    elif doc.education_level == "High Education Level":
        education_level = 4
    elif doc.education_level == "Above High Education Level":
        education_level = 5
    
    return education_level


def get_occupation_status(doc):
    if doc.currently_working == "Yes":
        occupation_status = 1
    elif doc.currently_working == "No":
        occupation_status = 2
    
    return occupation_status


def get_marital_status(doc):
    if doc.marital_status == "Married":
        marital_status = 2
    elif doc.marital_status == "Widowed":
        marital_status = 4
    elif doc.marital_status == "Divorced":
        marital_status = 3
    elif doc.marital_status == "Single":
        marital_status = 1
    elif doc.marital_status == "Separated":
        marital_status = 5
    
    return marital_status


def get_ben_requestor_relationtype(doc):
    if doc.ben_requestor_relationtype == "Relative to the subvention requestor":
        ben_requestor_relationtype = 2
    elif doc.ben_requestor_relationtype == "The same subvention requestor":
        ben_requestor_relationtype = 1
    
    return ben_requestor_relationtype


def get_residence_city(doc):
    if doc.city == "Doha":
        residence_city = 1
    elif doc.city == "AL Khoar":
        residence_city = 3
    elif doc.city == "Al Daayen":
        residence_city = 4
    elif doc.city == "Umm Salal":
        residence_city = 5
    elif doc.city == "Al Wakra":
        residence_city = 8
    elif doc.city == "Al Rayan":
        residence_city = 7
    elif doc.city == "Ash Shamal":
        residence_city = 2
    elif doc.city == "AL Shehanyia":
        residence_city = 6

    return residence_city


def get_beneficiary_obligation_set(doc):
    beneficiary_obligation_set = []
    if doc.rent_obligation == 1:
        beneficiary_obligation_set.append(
            {
                "installmentsCount": doc.rent_obligations_installments_count,
                "periodicType": get_periodic_type(doc.rent_obligation_periodicity),
                "benObligationType": 1,
                "amount": doc.rent_amount,
                "notes": doc.rent_obligations_note
            }
        )

    if doc.family_obligation == 1:
        beneficiary_obligation_set.append(
            {
                "installmentsCount": doc.family_obligations_installments_count,
                "periodicType": get_periodic_type(doc.family_obligation_periodicity),
                "benObligationType": 4,
                "amount": doc.family_expenses,
                "notes": doc.family_obligations_note
            }
        )

    if doc.debt_obligation == 1:
        beneficiary_obligation_set.append(
            {
                "installmentsCount": doc.debt_obligations_installments_count,
                "periodicType": get_periodic_type(doc.debt_obligation_periodicity),
                "benObligationType": 5,
                "amount": doc.bank_payments_amount,
                "notes": doc.debt_obligations_note
            }
        )

    if doc.treatment_obligation == 1:
        beneficiary_obligation_set.append(
            {
                "installmentsCount": doc.treatment_obligation_installments_count,
                "periodicType": get_periodic_type(doc.treatment_obligation_periodicity),
                "benObligationType": 3,
                "amount": doc.treatment_amount,
                "notes": doc.treatment_obligations_note
            }
        )

    if doc.tuition_obligation == 1:
        beneficiary_obligation_set.append(
            {
                "installmentsCount": doc.tuition_obligation_installments_count,
                "periodicType": get_periodic_type(doc.tuition_obligation_periodicity),
                "benObligationType": 2,
                "amount": doc.tuition_amount,
                "notes": doc.tuition_obligations_note
            }
        )

    # if doc.other_expenses:
    #     beneficiary_obligation_set.append(
    #         {
    #             "installmentsCount": doc.obligations_installments_count,
    #             "periodicType": get_periodic_type(doc.obligation_periodicity),
    #             "benObligationType": 6,
    #             "amount": doc.other_expenses,
    #             "notes": doc.obligation_notes
    #         }
    #     )
    
    return beneficiary_obligation_set


def get_beneficiary_income_set(doc):
    beneficiary_income_set = []
    if doc.ben_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.ben_periodic_type),
                "benIncomeType": 1,
                "amount": doc.salary_amount,
                "notes": doc.benficiary_note
            }
        )

    if doc.family_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.family_periodic_type),
                "benIncomeType": 5,
                "amount": doc.family_income_amount,
                "notes": doc.family_note
            }
        )

    if doc.children_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.children_periodic_type),
                "benIncomeType": 5,
                "amount": doc.family_children_salary,
                "notes": doc.children_note
            }
        )

    if doc.family_extra == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.extra_periodic_type),
                "benIncomeType": 5,
                "amount": doc.family_extra_salary,
                "notes": doc.family_extra_note
            }
        )

    if doc.private_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.private_business_periodicity),
                "benIncomeType": 2,
                "amount": doc.private_business_amount,
                "notes": doc.private_note
            }
        )

    if doc.stock_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.stock_market_periodicity),
                "benIncomeType": 3,
                "amount": doc.stock_market_income,
                "notes": doc.stock_market_note
            }
        )

    if doc.rent_income == 1:
        beneficiary_income_set.append(
            {
                "periodicType": get_income_periodic_type(doc.rent_periodic_type),
                "benIncomeType": 4,
                "amount": doc.rent_income_amount,
                "notes": doc.rent_note
            }
        )

    return beneficiary_income_set





def check_request_cooldowns(last_created_request) -> None:
    if last_created_request.rejected_date:
        if now_datetime() < last_created_request.rejected_date + relativedelta(months=3):
            frappe.throw(_("Three months must pass since the last rejected request before a new one can be created."))

    elif last_created_request.approved_for_aid_date:
        if now_datetime() < last_created_request.approved_for_aid_date + relativedelta(months=6):
            frappe.throw(_("Six months must pass since the last approved request before a new one can be created."))


class AccountRestrictedError(frappe.PermissionError):
    pass


def before_insert_request(doc, method):
    frappe.log_error("before_insert_request")
    user = frappe.session.user

    # submit_scholarship_application links the request to the registration it submits in the same
    # transaction, so that registration is not Accepted yet. Clients cannot set doc.flags.
    if doc.flags.is_new_scholarship_applicant:
        doc.request_date = now_datetime()
        return

    if frappe.get_value("Beneficiaries Registration", {"user": user}, "workflow_state") == "Accepted":
        beneficiary = frappe.get_value("Beneficiaries Registration", {"user": user}, "name")

        registration = frappe.db.get_value(
            "Beneficiaries Registration", beneficiary, ["is_account_restricted", "is_scholarship"], as_dict=True
        )
        if registration.is_account_restricted:
            raise AccountRestrictedError(_("Your account has been restricted because the scholarship has ended."))

        try:
            last_created_request = frappe.get_last_doc("Beneficiary Request", filters={"beneficiaries": beneficiary})
        except frappe.DoesNotExistError:
            last_created_request = None

        # A scholarship student may file several requests while earlier ones are still in review (P15-1).
        if last_created_request and not registration.is_scholarship:
            if last_created_request.workflow_state not in ["Rejected by Supervisor", "Rejected", "Approved", "Approved For Aid"]:
                frappe.throw(_("A previous request is pending review."))

            check_request_cooldowns(last_created_request)

        # set request ben id
        doc.beneficiaries = beneficiary
        doc.request_date = now_datetime()
        frappe.db.set_value("Beneficiaries Registration", beneficiary, "update_required", 0)

    else:
        frappe.throw("Beneficiary is Not Accepted. Refer to your email and update your registration.")

    # doc.save(ignore_permissions=True)


def new_subvention_request(doc, method):
    frappe.log_error("subvention_request")
    if doc.workflow_state == "Pending Specialist Approval" and not doc.request_id:
        # Get Sanadi Integration Settings
        BASE_URL, QID, USER_NAME, PASSWORD = get_sanadi_integration_settings()

        # Authentication
        url = f"{BASE_URL}eservices/api/v2/sanadi/auth/integration/login"
        headers = {
            "Content-Type": "application/json"
        }
        body = {
            "userName": USER_NAME,
            "userPassword": PASSWORD,
            "qId": QID,
            "lang": "EN"
        }

        response_auth = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

        if response_auth.status_code == 200:
            msg = f"Authentication response success: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

            # Validate Token
            url = f"{BASE_URL}eservices/api/v2/sanadi/auth/validate-token"
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": response_auth.json().get('rs').get('token')
            }

            response_val = requests.post(url=url, headers=headers, verify=False)

            if response_val.status_code == 200:
                msg = f"Validate response success: {response_val.json()}"
                frappe.log_error("validate response", msg)

                # save new request
                url = f"{BASE_URL}eservices/api/v2/sanadi/aids/subvention-request"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": response_auth.json().get('rs').get('token')
                }

                # Get the current date and time in the UTC timezone
                now = datetime.now()
                # # Subtract one day from the current date
                # one_day_ago = now - timedelta(days=1)
                # # Format the date and time as a string in the desired format
                # formatted_date_time = one_day_ago.strftime("%Y-%m-%dT%H:%M:%S.%f%z")
                # formatted_date_time = now.strftime("%Y-%m-%dT%H:%M:%S.%f%z")
                formatted_date = now.strftime("%Y-%m-%d")

                aid_lookup_parent_id, aid_lookup_id = get_aid_lookup_parent_id(doc)
                
                body = {
                    "creationDate": formatted_date,  
                    "benId": frappe.get_value("Beneficiaries Registration", doc.beneficiaries, "ben_id"),
                    "requestChannel": 1, 
                    "requestedAidAmount": doc.requested_amount, 
                    "requestSummary": doc.request_summary, 
                    "aidLookupId": aid_lookup_id, 
                    "aidLookupParentId": aid_lookup_parent_id
                }
                

                response_req = requests.post(url=url, headers=headers, data=json.dumps(body), verify=False)

                if response_req.status_code == 200:
                    msg = f"Subvention response success: {response_req.json()}"

                    # subvention_request_id = response_req.json().get('rs').get('id')
                    # query = f"""update `tabBeneficiary Request` set `request_id`={subvention_request_id}
                    #     where name="{doc.name}" """
                    # frappe.db.sql(query)
                    # frappe.db.commit()

                    # subvention_request_serial = response_req.json().get('rs').get('requestSerial')
                    # query = f"""update `tabBeneficiary Request` set `request_serial`={subvention_request_serial}
                    #     where name="{doc.name}" """
                    # frappe.db.sql(query)
                    # frappe.db.commit()

                    # subvention_request_full_serial = response_req.json().get('rs').get('requestFullSerial')
                    # query = f"""update `tabBeneficiary Request` set `request_fullserial`='{subvention_request_full_serial}'
                    #     where name="{doc.name}" """
                    # frappe.db.sql(query)
                    # frappe.db.commit()

                    subvention_request_id = response_req.json().get('rs').get('id')
                    subvention_request_serial = response_req.json().get('rs').get('requestSerial')
                    subvention_request_full_serial = response_req.json().get('rs').get('requestFullSerial')

                    query = f"""
                        update `tabBeneficiary Request` 
                        set `request_id`={subvention_request_id}, `request_serial`={subvention_request_serial}, `request_fullserial`='{subvention_request_full_serial}', `sanadi_creation_date`='{formatted_date}'
                        where name="{doc.name}" """
                    frappe.db.sql(query)
                    frappe.db.commit()


                    # attachment
                    url = f"{BASE_URL}eservices/api/v2/sanadi/aids/sanadi-attachment"
                    headers = {
                        "Authorization": response_auth.json().get('rs').get('token')
                    }

                    file_path = get_file_path(doc.declaration)
                    with open(file_path, 'rb') as file:
                        file_content = file.read()

                    data = {
                        "entity": json.dumps({
                            "attachmentType": 3,
                            "requestId": subvention_request_id,
                            "documentTitle": "Beneficiary Declaration"
                        })  # Entity JSON object as a string
                    }
                    
                    files = {
                        "content": (file_path, file_content)  # Binary file content
                    }

                    response_attach = requests.post(url=url, headers=headers, data=data, files=files, verify=False)

                    if response_attach.status_code == 200:
                        msg = f"Attachment response success: {response_attach.json()}"
                        frappe.log_error("attachment response", msg)
                    else:
                        msg = f"Attachment response fail: {response_attach.json()}"
                        frappe.log_error("attachment response", msg)


                else:
                    msg = f"Subvention response fail: {response_req.json()}"
                    frappe.log_error("subvention response", msg)
                
            else:
                msg = f"Validate response fail: {response_val.json()}"
                frappe.log_error("validate response", msg)

        else:
            msg = f"Authentication response fail: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

    # elif doc.workflow_state == "Rejected by Supervisor":
    #     frappe.sendmail(
    #         recipients=frappe.get_value("Beneficiaries Registration", doc.beneficiaries, "email"),
    #         subject="AFIF - Beneficiary Request",
    #         message="Status - Rejected by Supervisor"
    #     )



class UnmappedAidLookupError(frappe.ValidationError):
    pass


def get_aid_lookup_parent_id(doc):
    aid_lookup_parent_id = aid_lookup_id = None
    if doc.request_category == "Medical Assistance":
        aid_lookup_parent_id = 10020
        if doc.medical_assistance == "Medication":
             aid_lookup_id = 1002020
        elif doc.medical_assistance == "Medical Procedures":
             aid_lookup_id = 1002010
        elif doc.medical_assistance == "Medical Supplies":
             aid_lookup_id = 1002030
        elif doc.medical_assistance == "Medical Equipment":
             aid_lookup_id = 1002040
        elif doc.medical_assistance == "Natural Treatment":
             aid_lookup_id = 1002050
        elif doc.medical_assistance == "Other Medical Assistance":
             aid_lookup_id = 1002060

    elif doc.request_category == "Social Assistance":
        aid_lookup_parent_id = 10030
        if doc.social_assistance == "Garmeen":
             aid_lookup_id = 1003010
        elif doc.social_assistance == "Orphan sponsorship":
             aid_lookup_id = 1003020
        elif doc.social_assistance == "Marriage assistance":
             aid_lookup_id = 1003030
        elif doc.social_assistance == "Economic empowerment assistance":
             aid_lookup_id = 1003040
        elif doc.social_assistance == "Travel ticket assistance":
             aid_lookup_id = 1003050
        elif doc.social_assistance == "Widow assistance":
             aid_lookup_id = 1003060
        elif doc.social_assistance == "Divorced women assistance":
             aid_lookup_id = 1003070
        elif doc.social_assistance == "Elderly assistance":
             aid_lookup_id = 1003080
        elif doc.social_assistance == "Unemployed assistance":
             aid_lookup_id = 1003090
        elif doc.social_assistance == "Visitor assistance":
             aid_lookup_id = 10030100
        elif doc.social_assistance == "Emergency assistance":
             aid_lookup_id = 10030110
        elif doc.social_assistance == "Psychological support assistance":
             aid_lookup_id = 10030120
        elif doc.social_assistance == "Other social assistance":
             aid_lookup_id = 10030130

    elif doc.request_category == "Education Assistance":
        aid_lookup_parent_id = 10010
        if doc.educational_assistance == "Tuition Fees":
             aid_lookup_id = 1001010
        elif doc.educational_assistance == "Transportation Fees":
             aid_lookup_id = 1001020
        elif doc.educational_assistance == "Books And Resources":
             aid_lookup_id = 1001030
        elif doc.educational_assistance == "Educational Equipment":
             aid_lookup_id = 1001040
        # Temporarily sent as Other Educational Assistance until Sanadi has a Scholarship code (plan OQ6).
        elif doc.educational_assistance in ("Other Educational Assistance", "Scholarship"):
             aid_lookup_id = 1001050

    elif doc.request_category == "Family Assistance":
        aid_lookup_parent_id = 20010
        if doc.family_assistance == "Emergency lump-sum financial assistance":
             aid_lookup_id = 2001010
        elif doc.family_assistance == "Monthly financial assistance":
             aid_lookup_id = 2001020
        elif doc.family_assistance == "In-kind assistance":
             aid_lookup_id = 2001030
        elif doc.family_assistance == "Family nursery sponsorship":
             aid_lookup_id = 2001040
        elif doc.family_assistance == "Seasonal financial assistance":
             aid_lookup_id = 2001050
        elif doc.family_assistance == "Food basket (food aid)":
             aid_lookup_id = 2001060
        elif doc.family_assistance == "In-kind assistance with a monthly shopping card":
             aid_lookup_id = 2001070
        elif doc.family_assistance == "In-kind assistance with a Ramadan shopping card":
             aid_lookup_id = 2001080
        elif doc.family_assistance == "Utility bills":
             aid_lookup_id = 2001090
        elif doc.family_assistance == "Fines support":
             aid_lookup_id = 20010100
        elif doc.family_assistance == "Other family assistance":
             aid_lookup_id = 20010110

    elif doc.request_category == "Housing Assistance":
        aid_lookup_parent_id = 20020
        if doc.housing_assistance == "Rent support":
             aid_lookup_id = 2002010
        elif doc.housing_assistance == "Land purchase":
             aid_lookup_id = 2002020
        elif doc.housing_assistance == "Real estate purchase":
             aid_lookup_id = 2002030
        elif doc.housing_assistance == "Land purchase and construction":
             aid_lookup_id = 2002040
        elif doc.housing_assistance == "Demolition and construction":
             aid_lookup_id = 2002050
        elif doc.housing_assistance == "Maintenance and restoration":
             aid_lookup_id = 2002060
        elif doc.housing_assistance == "Furnishing support":
             aid_lookup_id = 2002070
        elif doc.housing_assistance == "Other social housing assistance":
             aid_lookup_id = 2002080

    elif doc.request_category == "Training Assistance":
        aid_lookup_parent_id = 30010
        if doc.training_assistance == "Secretarial training":
            aid_lookup_id = 3001010
        elif doc.training_assistance == "Entrepreneurship training":
            aid_lookup_id = 3001020
        elif doc.training_assistance == "Student training":
            aid_lookup_id = 3001030
        elif doc.training_assistance == "Prisoner training":
            aid_lookup_id = 3001040
        elif doc.training_assistance == "Other training and rehabilitation":
            aid_lookup_id = 3001050

    elif doc.request_category == "Awareness Assistance":
        aid_lookup_parent_id = 30020
        if doc.awareness_assistance == "National Awareness":
             aid_lookup_id = 3002010
        elif doc.awareness_assistance == "Cultural Awareness":
             aid_lookup_id = 3002020
        elif doc.awareness_assistance == "Social Awareness":
             aid_lookup_id = 3002030
        elif doc.awareness_assistance == "Health Awareness":
             aid_lookup_id = 3002040
        elif doc.awareness_assistance == "Environmental Awareness":
             aid_lookup_id = 3002050
        elif doc.awareness_assistance == "Charitable Awareness":
             aid_lookup_id = 3002060
        elif doc.awareness_assistance == "Consumer Awareness":
             aid_lookup_id = 3002070
        elif doc.awareness_assistance == "Other Awareness Assistance":
             aid_lookup_id = 3002080

    if not (aid_lookup_parent_id and aid_lookup_id):
        frappe.throw(
            frappe._("No Sanadi aid lookup id is mapped for this {0} subcategory.").format(
                frappe._(doc.request_category or "")
            ),
            UnmappedAidLookupError,
        )

    return aid_lookup_parent_id, aid_lookup_id





# def update_subvention_request(doc, method):
#     frappe.log_error("update subvention_request")
#     # Authentication
#     url = "https://api.raca.gov.qa/eservices/api/v2/sanadi/auth/integration/login"
#     headers = {
#         "Content-Type": "application/json"
#     }
#     body = {
        #     "userName": "int_afif",
        #     "userPassword": "TRu_osaRA4+1",
        #     "qId": 28981808830,
        #     "lang": "EN"
        # }

#     response_auth = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

#     if response_auth.status_code == 200:
#         msg = f"Authentication response success: {response_auth.json()}"
#         frappe.log_error("authentication response", msg)

#         # Validate Token
#         url = "https://stgapi.raca.gov.qa/eservices/api/v2/sanadi/auth/validate-token"
#         headers = {
#             "Accept": "application/json",
#             "Content-Type": "application/json",
#             "Authorization": response_auth.json().get('rs').get('token')
#         }

#         response_val = requests.post(url=url, headers=headers, verify=False)

#         if response_val.status_code == 200:
#             msg = f"Validate response success: {response_val.json()}"
#             frappe.log_error("validate response", msg)

#             # update request
#             url = "https://stgapi.raca.gov.qa/eservices/api/v2/sanadi/aids/subvention-request"
#             headers = {
#                 "Content-Type": "application/json",
#                 "Authorization": response_auth.json().get('rs').get('token')
#             }

#             # Get the current date and time in the UTC timezone
#             now = datetime.now()
#             # Format the date and time as a string in the desired format
#             formatted_date_time = now.strftime("%Y-%m-%dT%H:%M:%S.%f%z")

#             aid_lookup_parent_id, aid_lookup_id = get_aid_lookup_parent_id(doc)

#             body = {
#                 "benId": frappe.get_value("Beneficiaries Registration", doc.beneficiaries, "ben_id"),
#                 "requestSerial": doc.request_serial,
#                 "requestFullSerial": doc.request_full_serial,
#                 "requestChannel": 1,
#                 "requestedAidAmount": doc.requested_amount,
#                 "requestSummary": doc.request_summary,
#                 "creationDate": formatted_date_time,
#                 "status": 2,
#                 "orgId": 85,
#                 "orgUserId": 509,
#                 "aidLookupId": aid_lookup_id,
#                 "aidLookupParentId": aid_lookup_parent_id,
#                 "id": doc.request_id
#             }
            
#             frappe.log_error("body", body)

#             response_put = requests.put(url=url, headers=headers, data=json.dumps(body), verify=False)

#             if response_put.status_code == 200:
#                 msg = f"Update response success: {response_put.json()}"
#                 frappe.log_error("update response", msg)

#             else:
#                 msg = f"Update response fail: {response_put.json()}"
#                 frappe.log_error("update response", msg)

#         else:
#             msg = f"Validate response fail: {response_val.json()}"
#             frappe.log_error("validate response", msg)

#     else:
#         msg = f"Authentication response fail: {response_auth.json()}"
#         frappe.log_error("authentication response", msg)




def update_subvention_request_status(doc, method):
    frappe.log_error("update subvention_request status")

    if doc.workflow_state == "Rejected" or doc.workflow_state == "Approved":
        # Get Sanadi Integration Settings
        BASE_URL, QID, USER_NAME, PASSWORD = get_sanadi_integration_settings()

        # Authentication
        url = f"{BASE_URL}eservices/api/v2/sanadi/auth/integration/login"
        headers = {
            "Content-Type": "application/json"
        }
        body = {
            "userName": USER_NAME,
            "userPassword": PASSWORD,
            "qId": QID,
            "lang": "EN"
        }

        response_auth = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

        if response_auth.status_code == 200:
            msg = f"Authentication response success: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

            # Validate Token
            url = f"{BASE_URL}eservices/api/v2/sanadi/auth/validate-token"
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": response_auth.json().get('rs').get('token')
            }

            response_val = requests.post(url=url, headers=headers, verify=False)

            if response_val.status_code == 200:
                msg = f"Validate response success: {response_val.json()}"
                frappe.log_error("validate response", msg)

                # update request status
                if doc.workflow_state == "Rejected":
                    url = f"{BASE_URL}eservices/api/v2/sanadi/aids/subvention-request/cancel"
                elif doc.workflow_state == "Approved":
                    url = f"{BASE_URL}eservices/api/v2/sanadi/aids/subvention-request/approve"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": response_auth.json().get('rs').get('token')
                }
                body = {
                    "requestId": doc.request_id,
                    "reason": "Approved" if doc.workflow_state == "Approved" else "Rejected"
                }
                frappe.log_error("body", body)

                response_put_status = requests.put(url=url, headers=headers, data=json.dumps(body), verify=False)

                if response_put_status.status_code == 200:
                    msg = f"Update status response success: {response_put_status.json()}"
                    frappe.log_error("update status response", msg)

                else:
                    msg = f"Update status response fail: {response_put_status.json()}"
                    frappe.log_error("update status response", msg)

            else:
                msg = f"Validate response fail: {response_val.json()}"
                frappe.log_error("validate response", msg)

        else:
            msg = f"Authentication response fail: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

    # if doc.workflow_state == "Rejected":
    #     frappe.sendmail(
    #         recipients=frappe.get_value("Beneficiaries Registration", doc.beneficiaries, "email"),
    #         subject="AFIF - Beneficiary Request",
    #         message="Status - Rejected"
    #     )


            


# def set_suggested_amount(doc, method):
#     frappe.log_error("set_suggested_amount")
#     if doc.beneficiary_request:
#         query = f"""update `tabBeneficiary Aid` set `suggested_amount`={frappe.get_value("Beneficiary Request", doc.beneficiary_request, "approved_amount")}
#             where name="{doc.name}" """
#         frappe.db.sql(query)
#         frappe.db.commit()


def set_aid_amount(doc, method):
    frappe.log_error("set_aid_amount")
    if len(doc.committee_amount) > 0:
        total_amount = 0
        for amount in doc.committee_amount:
            total_amount += float(amount.suggested_amount)
        average_amount = total_amount/int(len(doc.committee_amount))

        # if average_amount > float(frappe.get_value("Beneficiary Request", doc.beneficiary_request, "approved_amount")):
        #     frappe.throw("Aid Amount can't be more than Approved Amount")

        query = f"""update `tabBeneficiary Aid` set `aid_amount`={average_amount}
            where name="{doc.name}" """
        frappe.db.sql(query)


def set_aid_total_amount(doc, method):
    frappe.log_error("set_aid_total_amount")
    aid_amount, nb_installements = frappe.db.get_value(doc.doctype, doc.name, ["aid_amount", "nb_installements"])
    if aid_amount and nb_installements:
        aid_total_amount = float(aid_amount) * float(nb_installements)
        query = f"""update `tabBeneficiary Aid` set `aid_total_amount`={aid_total_amount}
            where name="{doc.name}" """
        frappe.db.sql(query)
        doc.reload()


class SanadiAidDateError(frappe.ValidationError):
    pass


def validate_aid_dates(doc):
    if not doc.approval_date or not doc.payment_date:
        throw_aid_date_error(_("Set the Approval Date and the Payment Date before you approve the aid."))

    approval_date = getdate(doc.approval_date)
    if getdate(doc.payment_date) < approval_date:
        throw_aid_date_error(
            _("The Payment Date ({0}) cannot be before the Approval Date ({1}). Change the Payment Date, then approve the aid again.").format(
                formatdate(doc.payment_date), formatdate(approval_date)
            )
        )

    sanadi_creation_date = frappe.db.get_value("Beneficiary Request", doc.beneficiary_request, "sanadi_creation_date")
    if sanadi_creation_date and approval_date < getdate(sanadi_creation_date):
        throw_aid_date_error(
            _("The Approval Date ({0}) cannot be before the date the request was created in Sanadi ({1}).").format(
                formatdate(approval_date), formatdate(sanadi_creation_date)
            )
        )


def throw_aid_date_error(message):
    frappe.throw(message, SanadiAidDateError, title=_("Aid Request Failed"))


def new_aid_request(doc, method):
    frappe.log_error("new aid request")
    if doc.workflow_state == "Approved":
        validate_aid_dates(doc)

        # Get Sanadi Integration Settings
        BASE_URL, QID, USER_NAME, PASSWORD = get_sanadi_integration_settings()

        # Authentication
        url = f"{BASE_URL}eservices/api/v2/sanadi/auth/integration/login"
        headers = {
            "Content-Type": "application/json"
        }
        body = {
            "userName": USER_NAME,
            "userPassword": PASSWORD,
            "qId": QID,
            "lang": "EN"
        }

        response_auth = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

        if response_auth.status_code == 200:
            msg = f"Authentication response success: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

            # Validate Token
            url = f"{BASE_URL}eservices/api/v2/sanadi/auth/validate-token"
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": response_auth.json().get('rs').get('token')
            }

            response_val = requests.post(url=url, headers=headers, verify=False)

            if response_val.status_code == 200:
                msg = f"Validate response success: {response_val.json()}"
                frappe.log_error("validate response", msg)

                # aid request
                url = f"{BASE_URL}eservices/api/v2/sanadi/aids/subvention-aid"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": response_auth.json().get('rs').get('token')
                }

                request_doc = frappe.get_doc("Beneficiary Request", doc.beneficiary_request)
                aid_lookup_parent_id, aid_lookup_id = get_aid_lookup_parent_id(request_doc)
                doner_id = get_doner_id(doc)
                periodic_type = get_periodic_type(doc.payment_periodicity)

                payment_date = str(doc.payment_date)
                payment_date = datetime.strptime(payment_date, "%Y-%m-%d")
                # Convert the datetime object to the desired format "YYYY-  MM-DDTHH:mm:ssZ"
                payment_date_formatted = payment_date.strftime("%Y-%m-%dT%H:%M:%SZ")
                
                approval_date = str(doc.approval_date)
                approval_date = datetime.strptime(approval_date, "%Y-%m-%d")
                # Convert the datetime object to the desired format "YYYY-MM-DDTHH:mm:ssZ"
                approval_date_formatted = approval_date.strftime("%Y-%m-%dT%H:%M:%SZ")

                body = {
                    "subventionRequestId": int(request_doc.request_id),
                    "aidLookupId": aid_lookup_id,
                    "aidLookupParentId": aid_lookup_parent_id,
                    "donorId": doner_id,
                    "installmentsCount": 0 if doc.payment_periodicity == "One Time" else int(doc.nb_installements),
                    "approvalDate": approval_date_formatted,
                    "periodicType": periodic_type,
                    "aidAmount": float(doc.aid_amount),
                    "aidSuggestedAmount": int(doc.suggested_amount),
                    "aidDescription": doc.disbursement_decision,
                    "aidStartPayDate": payment_date_formatted
                }
                frappe.log_error("body", body)

                response_aid = requests.post(url=url, headers=headers, data=json.dumps(body), verify=False)

                if response_aid.status_code == 200:
                    msg = f"Aid response success: {response_aid.json()}"
                    frappe.log_error("aid response", msg)

                else:
                    msg = f"Aid response fail: {response_aid.json()}"
                    frappe.log_error("aid response", msg)

                    frappe.throw(
                        _("Sanadi refused the aid: {0}").format(
                            frappe.utils.escape_html(get_sanadi_failure_reason(response_aid))
                        ),
                        title=_("Aid Request Failed"),
                    )

            else:
                msg = f"Validate response fail: {response_val.json()}"
                frappe.log_error("validate response", msg)
                frappe.throw("Sanadi token validation failed", title="Aid Request Failed")

        else:
            msg = f"Authentication response fail: {response_auth.json()}"
            frappe.log_error("authentication response", msg)
            frappe.throw("Sanadi authentication failed", title="Aid Request Failed")



def get_doner_id(doc):
    if doc.doner_id == "Donor Entity":
        return 1
    elif doc.doner_id == "Doner":
        return 2

    frappe.throw("Donor ID must be selected before approving the aid.")


def get_periodic_type(doc):
    if doc == "Monthly":
        periodic_type = 1
    elif doc == "One Time":
        periodic_type = 2

    return periodic_type


def get_income_periodic_type(doc):
    if doc == "Monthly":
        periodic_type = 2
    elif doc == "Yearly":
        periodic_type = 1 
    elif doc == "Others":
        periodic_type = 3

    return periodic_type



def set_committee_member(doc, method):
    frappe.log_error("set_committee_member")
    if len(doc.committee_amount) > 0:
        for amount in doc.committee_amount:
            if amount.suggested_amount and not amount.committee_member:
                amount.committee_member = frappe.session.user
                amount.full_name = frappe.get_value("User", frappe.session.user, "full_name")


def set_approval_date(doc, method):
    frappe.log_error("set_approval_date", doc.workflow_state)
    if doc.workflow_state == "Approved" and not doc.approval_date:
        doc.approval_date = today()


# @frappe.whitelist()
# def get_existing_doc(id):
#     if frappe.db.exists("Beneficiaries Registration", {"ben_primary_idnumber": id}):
#         doc = frappe.get_doc("Beneficiaries Registration", {"ben_primary_idnumber": id})
#         return doc
#     else:
#         return None

# @frappe.whitelist()
# def get_existing_doc(id, dir):
#     if frappe.db.exists("Beneficiaries Registration", {"ben_primary_idnumber": id}):
#         user_id = frappe.get_value("Beneficiaries Registration", {"ben_primary_idnumber": id}, "user")

#         # split the user_id
#         user, domain = user_id.split("@")
        
#         # hide the middle part of the user with asterisks
#         if len(user) > 2:
#             hidden_user = user[0] + "*" * (len(user) - 2) + user[-1]
#         else:
#             hidden_user = user[0] + "*"
        
#         # hide the middle part of the domain with asterisks
#         domain_name, domain_extension = domain.split(".")
#         if len(domain_name) > 2:
#             hidden_domain_name = domain_name[0] + "*" * (len(domain_name) - 2) + domain_name[-1]
#         else:
#             hidden_domain_name = domain_name[0] + "*"
        

#         hidden_user_id = f"{hidden_user}@{hidden_domain_name}.{domain_extension}"
        
#         if dir == "rtl":
#             msg = f"{id} مرتبط بالفعل بالحساب {hidden_user_id}"
#         else:
#             msg = f"{id} is already associated with {hidden_user_id}"
#         return msg

#     else:
#         return None

@frappe.whitelist()
def get_existing_doc(user, id, dir):
    existing = frappe.get_all(
        "Beneficiaries Registration",
        filters={
            "ben_primary_idnumber": id,
            "user": ["!=", user]
        },
        fields=["user"],
        limit=1
    )

    if existing:
        user_id = existing[0].user

        # Split and mask the user_id for privacy
        user, domain = user_id.split("@")
        hidden_user = user[0] + "*" * (len(user) - 2) + user[-1] if len(user) > 2 else user[0] + "*"

        domain_name, domain_extension = domain.split(".")
        hidden_domain_name = domain_name[0] + "*" * (len(domain_name) - 2) + domain_name[-1] if len(domain_name) > 2 else domain_name[0] + "*"

        hidden_user_id = f"{hidden_user}@{hidden_domain_name}.{domain_extension}"

        if dir == "rtl":
            msg = "رقم البطاقة الشخصية مسجل مسبقًا. يرجى تسجيل الدخول باستخدام الحساب المسجل مسبقًا."
        else:
            msg = "This Personal ID is already registered. Please sign in to the existing account."
        return msg

    return None




@frappe.whitelist()
def get_field_values(user):
    data = None
    
    if frappe.db.exists("Beneficiaries Registration", {"user": user}):
        data = frappe.db.get_value(
            "Beneficiaries Registration", 
            {"user": user}, 
            [
                "en_name", "ar_name", "date_of_birth", "ben_nationality", "phone_number", "ben_primary_idtype", 
                "ben_primary_idnumber", "card_expiry_date", "passport_number", "passport_expiry_date", "status"
            ], 
            as_dict=True
        )

    return data
    # return frappe.get_value("User", user, "full_name")



# # update User language from language picker
# @frappe.whitelist()
# def update_user_language(user, language):
#     user_doc = frappe.get_doc("User", user)
#     user_doc.language = language
#     user_doc.save()

# @frappe.whitelist()
# def get_user_language(user):
#     user_doc = frappe.get_doc("User", user)
#     language = user_doc.language
#     return language


# scheduler
# def expire_documents():
#     documents = frappe.get_all('Beneficiary Request', filters={'status': ('!=', 'Expired'), 'declaration': ['=', '']}, fields=['name', 'request_date'])
#     for doc in documents:
#         submission_date = doc.request_date
#         frappe.log_error("submission_date", submission_date)
#         expiration_date = add_business_days(submission_date, 3)
#         frappe.log_error("expiration_date", expiration_date)
#         if now_datetime() >= expiration_date:
#             # Update the status to 'Expired' if 3 business days have passed
#             expired_doc = frappe.get_doc('Beneficiary Request', doc.name)
#             expired_doc.status = 'Expired'
#             expired_doc.save()

# def add_business_days(start_date, business_days):
#     current_date = start_date
#     while business_days > 0:
#         current_date += timedelta(days=1)
#         if current_date.weekday() not in [4, 5]:
#             business_days -= 1
#     return current_date





def beneficiary_update_required_status():
    frappe.log_error("beneficiary_update_required_status")
    # Calculate the date thresholds
    three_months_ago = now_datetime() - relativedelta(months=3) + timedelta(days=1)
    six_months_ago = now_datetime() - relativedelta(months=6) + timedelta(days=1)
    ten_days_ago = now_datetime() - relativedelta(days=10)

    beneficiary_list = frappe.get_all(
        "Beneficiaries Registration",
        filters={"status": 'Accepted', "workflow_state": 'Accepted'},
        fields=["name", "registration_acceptance_date", "update_required", "last_required_update_date"]
    )
    frappe.log_error("beneficiary_list", beneficiary_list)

    for beneficiary in beneficiary_list:
        try:
            last_required_update_date = beneficiary.get("last_required_update_date")
    
            filters = {
                "beneficiaries": beneficiary.get("name")
            }

            if last_required_update_date:
                filters["creation"] = [">", last_required_update_date]

            last_request = frappe.get_last_doc("Beneficiary Request", filters=filters)

        except frappe.DoesNotExistError:
            last_request = None
            frappe.log_error("No last request")

        update_required = int(beneficiary.get("update_required") or 0)
        if last_request and not update_required:
            # Check if Request was Rejected 3+ Months Ago or Approved for Aid 6+ Months Ago
            acceptance_date = beneficiary.get("registration_acceptance_date")
            if acceptance_date and acceptance_date >= ten_days_ago:
                frappe.log_error("Acceptance date is within the last 10 days", beneficiary.get("name"))
                continue

            is_rejected_and_old = (
                last_request.status in ["Rejected", "Rejected by Supervisor"]
                and last_request.rejected_date
                and last_request.rejected_date <= three_months_ago
            )

            is_approved_and_old = (
                last_request.status == "Approved For Aid"
                and last_request.approved_for_aid_date
                and last_request.approved_for_aid_date <= six_months_ago
            )

            if is_rejected_and_old or is_approved_and_old:
                frappe.log_error("is_rejected_and_old or is_approved_and_old", last_request.name)
                clear_attachments_and_update_status(beneficiary.get("name"))

        elif beneficiary.get("registration_acceptance_date") <= ten_days_ago:
            frappe.log_error("registration_acceptance_date <= ten_days_ago", beneficiary.get("name"))
            clear_attachments_and_update_status(beneficiary.get("name"))
        
    frappe.log_error(".")


def clear_attachments_and_update_status(beneficiary_name):
    # Raw SQL would drop only the File rows; delete_doc runs File.on_trash, which also removes the file from disk.
    for file_name in frappe.get_all(
        "File",
        filters={"attached_to_doctype": "Beneficiaries Registration", "attached_to_name": beneficiary_name},
        pluck="name",
    ):
        frappe.delete_doc("File", file_name, ignore_permissions=True, force=True)

    # Clear attachment fields
    clear_attachment_fields(beneficiary_name)

    # Update Beneficiary status and workflow state
    frappe.db.set_value("Beneficiaries Registration", beneficiary_name, "status", "Update Required")
    frappe.db.set_value("Beneficiaries Registration", beneficiary_name, "last_required_update_date", now_datetime())
    frappe.db.set_value("Beneficiaries Registration", beneficiary_name, "workflow_state", "Update Required")
    frappe.db.set_value("Beneficiaries Registration", beneficiary_name, "update_required", 1)


def clear_attachment_fields(beneficiary_name):
    fields_to_clear = [
        "copy_of_court_judgment", "qid", "passport", "wife_id", "wife_passport",
        "children_identification", "rent_contract", "property_deed", "bank_statement",
        "wife_bank_statement", "wife_credit_certificate", "beneficiary_credit_certificate",
        "children_bank_statement", "children_credit_information", "social_security_certificate",
        "partner_work_certificate", "employment_certificate", "metrash_adress",
        "additional_documents", "vehicle_certificate", "iban_picture",
        "children_schooling_proof", "special_needs_certificate", "removal_memorandum",
        "termination_letter", "nonmarriage_proof", "divorce_paper", "partner_death_certificate",
        "id_coresidents", "id_sponsored"
    ]

    fields_update_query = ", ".join([f"`{field}` = NULL" for field in fields_to_clear])

    update_query = f"""
        UPDATE `tabBeneficiaries Registration`
        SET {fields_update_query}
        WHERE name = %s
    """
    frappe.log_error("update_query", update_query)
    frappe.db.sql(update_query, (beneficiary_name,))

    # Additional attachments live in a child table, not a column on the parent
    frappe.db.delete("Beneficiary Additional Document", {
        "parent": beneficiary_name,
        "parenttype": "Beneficiaries Registration",
        "parentfield": "additional_attachments",
    })





def validate_subvention_request(doc, method):
    if doc.workflow_state == "Pending Specialist Approval" and not doc.request_id:
        # Get Sanadi Integration Settings
        BASE_URL, QID, USER_NAME, PASSWORD = get_sanadi_integration_settings()

        # Authentication
        url = f"{BASE_URL}eservices/api/v2/sanadi/auth/integration/login"
        headers = {
            "Content-Type": "application/json"
        }
        body = {
            "userName": USER_NAME,
            "userPassword": PASSWORD,
            "qId": QID,
            "lang": "EN"
        }

        response_auth = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

        if response_auth.status_code == 200:
            msg = f"Authentication response success: {response_auth.json()}"
            frappe.log_error("authentication response", msg)

            # Validate Token
            url = f"{BASE_URL}eservices/api/v2/sanadi/auth/validate-token"
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": response_auth.json().get('rs').get('token')
            }

            response_val = requests.post(url=url, headers=headers, verify=False)

            if response_val.status_code == 200:
                msg = f"Validate response success: {response_val.json()}"
                frappe.log_error("validate response", msg)
 
                # active requests
                url = f"{BASE_URL}eservices/api/v2/sanadi/aids/subvention-request/search"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": response_auth.json().get('rs').get('token')
                }
                body = {
                    "status": 2,
                    "beneficiary": {
                        "benPrimaryIdNumber": frappe.get_value("Beneficiaries Registration", doc.beneficiaries, "ben_primary_idnumber")
                    }
                }
                response_req = requests.post(url=url, data=json.dumps(body), headers=headers, verify=False)

                if response_req.status_code == 200:
                    msg = f"Active requests response success: {response_req.json()}"
                    frappe.log_error("active requests response", msg)

                    if response_req.json().get('count') > 0:
                        frappe.throw('The beneficiary already has an active request.')
                
                else:
                    msg = f"Active requests response fail: {response_req.json()}"
                    frappe.log_error("active requests response", msg)
                    frappe.throw("Active requests search failed.")

            else:
                msg = f"Validate response fail: {response_val.json()}"
                frappe.log_error("validate response", msg)

        else:
            msg = f"Authentication response fail: {response_auth.json()}"
            frappe.log_error("authentication response", msg)





def set_date_fields(doc, method):
    if doc.workflow_state == "Approved" and not doc.approved_for_aid_date:
        frappe.db.set_value("Beneficiary Request", doc.name, "approved_for_aid_date", now_datetime())
    
    elif doc.workflow_state in ["Rejected", "Rejected by Supervisor"] and not doc.rejected_date:
        frappe.db.set_value("Beneficiary Request", doc.name, "rejected_date", now_datetime())





def set_registration_acceptance_date():
    beneficiary_list = frappe.get_all(
        "Beneficiaries Registration",
        filters={"status": 'Accepted', "workflow_state": 'Accepted'},
        fields=["name", "registration_acceptance_date"]
    )

    for beneficiary in beneficiary_list:
        if not beneficiary.get("registration_acceptance_date"):
            comment_content = frappe.db.get_value("Comment", {"reference_doctype": "Beneficiaries Registration", "reference_name": beneficiary.get("name")}, "content")
            if comment_content == "Accepted" or comment_content == "تسجيل تم قبوله":
                accepted_date = frappe.db.get_value("Comment", {"reference_doctype": "Beneficiaries Registration", "reference_name": beneficiary.get("name")}, "creation")
                frappe.db.set_value("Beneficiaries Registration", beneficiary.get("name"), "registration_acceptance_date", accepted_date)


@frappe.whitelist()
def beneficiary_update_required_status_for_document(beneficiary_name):
    try:
        clear_attachments_and_update_status(beneficiary_name)

        return {"status": "success", "message": f"Done successfully."}

    except Exception as e:
        frappe.log_error(f"Error processing {beneficiary_name}: {str(e)}", "Beneficiary Update Error")
        return {"status": "error", "message": f"An error occurred: {str(e)}"}


@frappe.whitelist()
def change_beneficiary_linked_account(beneficiary_name, new_email):

    allowed_roles = {"System Manager", "Supervisor", "Specialist"}
    if not allowed_roles.intersection(frappe.get_roles()):
        frappe.throw("You are not permitted to change the linked account.", frappe.PermissionError)

    new_email = (new_email or "").strip().lower()
    frappe.utils.validate_email_address(new_email, throw=True)

    doc = frappe.get_doc("Beneficiaries Registration", beneficiary_name)
    old_user = doc.user

    if new_email == old_user:
        frappe.throw("This account is already linked to this beneficiary.")

    duplicate = frappe.db.exists(
        "Beneficiaries Registration",
        {"user": new_email, "name": ["!=", beneficiary_name]},
    )
    if duplicate:
        frappe.throw(f"This email is already linked to another beneficiary registration ({duplicate}).")

    if frappe.db.exists("User", new_email):

        new_user_doc = frappe.get_doc("User", new_email)
        if not new_user_doc.enabled:
            new_user_doc.enabled = 1
            new_user_doc.save(ignore_permissions=True)

        doc.user = new_email
        doc.email = new_email
        doc.save(ignore_permissions=True)
        set_record_owner(doc, new_email)

        if old_user and old_user not in ("Administrator", new_email):
            if not frappe.db.exists("Beneficiaries Registration", {"user": old_user}):
                old_user_doc = frappe.get_doc("User", old_user)
                old_user_doc.role_profiles = []
                old_user_doc.save(ignore_permissions=True)

    elif old_user and old_user != "Administrator" and frappe.db.exists("User", old_user):

        from frappe.model.rename_doc import rename_doc

  
        rename_doc("User", old_user, new_email, ignore_permissions=True, show_alert=False)
        frappe.db.set_value("User", new_email, "email", new_email)

        doc.reload()
        doc.email = new_email
        doc.save(ignore_permissions=True)
        set_record_owner(doc, new_email)

    else:

        frappe.get_doc({
            "doctype": "User",
            "email": new_email,
            "first_name": doc.en_name or doc.ar_name or new_email,
            "send_welcome_email": 1,
            "user_type": "Website User",
        }).insert(ignore_permissions=True)

        doc.user = new_email
        doc.email = new_email
        doc.save(ignore_permissions=True)
        set_record_owner(doc, new_email)

    frappe.db.commit()
    return {"status": "success", "message": f"Beneficiary account successfully re-linked to {new_email}."}


def set_record_owner(doc, new_owner):
    # owner is not updated by doc.save(), so set it directly on the parent and its child rows
    frappe.db.set_value(doc.doctype, doc.name, "owner", new_owner, update_modified=False)
    for table_field in doc.meta.get_table_fields():
        frappe.db.sql(
            f"""UPDATE `tab{table_field.options}` SET owner = %s
            WHERE parent = %s AND parenttype = %s AND parentfield = %s""",
            (new_owner, doc.name, doc.doctype, table_field.fieldname),
        )
