from . import __version__ as app_version

app_name = "afif"
app_title = "Afif"
app_publisher = "Akwad"
app_description = "Afif"
app_email = "support@akwad.qa"
app_license = "MIT"

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = "/assets/afif/css/afif.css"
# app_include_js = "/assets/afif/js/afif.js"
# app_include_js = "afif.bundle.js"
# app_include_js = "/assets/afif/afif.bundle.js"

# include js, css files in header of web template
# web_include_css = "/assets/afif/css/afif.css"
# web_include_js = "/assets/afif/js/afif.js"
# web_include_js = [
#     "/assets/afif/js/override.js",
#     "afif.bundle.js"
# ]
web_include_js = [
    "/assets/afif/js/custom_web_form.js",
    "/assets/afif/js/custom_web_form_list.js"
]

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "afif/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
#	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
#	"methods": "afif.utils.jinja_methods",
#	"filters": "afif.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "afif.install.before_install"
# after_install = "afif.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "afif.uninstall.before_uninstall"
# after_uninstall = "afif.uninstall.after_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "afif.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
#	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
#	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
#	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	# "*": {
	# 	"on_update": "method",
	# 	"on_cancel": "method",
	# 	"on_trash": "method"
	# }
    "Beneficiaries Registration": {
        # "after_insert": "afif.hooks_call.create_user",
        "after_insert": "afif.hooks_call.link_user",
        "on_update": "afif.hooks_call.create_new_beneficiary",
        "before_save": "afif.hooks_call.updated_status",
        "validate": [
            "afif.hooks_call.rejection_note",
            "afif.hooks_call.validate_passport_number",
            "afif.hooks_call.validate_unique_personal_id"
        ]
    },
    "Beneficiary Request": {
        "before_insert": "afif.hooks_call.before_insert_request",
        "validate": "afif.hooks_call.validate_subvention_request",
        "on_update": [
            "afif.hooks_call.new_subvention_request",
            # "afif.hooks_call.update_subvention_request",
            "afif.hooks_call.update_subvention_request_status",
            "afif.hooks_call.set_date_fields"
        ]
    },
    "Beneficiary Aid": {
        "on_update": [
            # "afif.hooks_call.set_suggested_amount",
            "afif.hooks_call.set_aid_amount",
            "afif.hooks_call.new_aid_request",
            "afif.hooks_call.set_aid_total_amount"
        ],
        "before_save": [
            "afif.hooks_call.set_committee_member",
            "afif.hooks_call.set_approval_date"
        ]
    },
    # "Rejection Note": {
    #     "on_submit": "afif.hooks_call.update_workflow_state"
    # },
    "User": {
        "after_insert": "afif.hooks_call.set_new_user_role_and_lang"
    }
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
#	"all": [
#		"afif.tasks.all"
#	],
#	"daily": [
#		"afif.tasks.daily"
#	],
#	"hourly": [
#		"afif.tasks.hourly"
#	],
#	"weekly": [
#		"afif.tasks.weekly"
#	],
#	"monthly": [
#		"afif.tasks.monthly"
#	],
# }

scheduler_events = {
    "daily": [
        # "afif.hooks_call.expire_documents"
        "afif.hooks_call.beneficiary_update_required_status"
    ],
    "hourly": [
        "afif.dibsy.reconcile_pending_donations",
    ],
    "cron": {
        # 09:00 site time, so donors aren't messaged at midnight
        "0 9 * * *": [
            "afif.recurring.run_daily_jobs",
        ],
    },
}


# Testing
# -------

# before_tests = "afif.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	# "frappe.desk.doctype.event.event.get_events": "afif.event.get_events"
    "frappe.integrations.oauth2_logins.custom": "afif.override.oauth2_logins.custom"
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
#	"Task": "afif.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["afif.utils.before_request"]
# after_request = ["afif.utils.after_request"]

# Job Events
# ----------
# before_job = ["afif.utils.before_job"]
# after_job = ["afif.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
#	{
#		"doctype": "{doctype_1}",
#		"filter_by": "{filter_by}",
#		"redact_fields": ["{field_1}", "{field_2}"],
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_2}",
#		"filter_by": "{filter_by}",
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_3}",
#		"strict": False,
#	},
#	{
#		"doctype": "{doctype_4}"
#	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
#	"afif.auth.validate"
# ]


boot_session = "afif.override.apply_overrides"

get_website_user_home_page = "afif.hooks_call.get_home_page"

override_whitelisted_methods = {
    "frappe.core.doctype.user.user.update_password": "afif.hooks_call.update_password",
}

website_route_rules = [
    {"from_route": "/signin", "to_route": "frontend"},
    {"from_route": "/register", "to_route": "frontend"},
    {"from_route": "/forgot-password", "to_route": "frontend"},
    {"from_route": "/beneficiary-profile", "to_route": "frontend"},
    {"from_route": "/request", "to_route": "frontend"},
    {"from_route": "/scholarship", "to_route": "frontend"},
    {"from_route": "/account", "to_route": "frontend"},
    {"from_route": "/donate", "to_route": "frontend"},
    {"from_route": "/donate/<path:app_path>", "to_route": "frontend"},
    {"from_route": "/recurring/<path:app_path>", "to_route": "frontend"},
]

website_redirects = [
    {"source": "/registration-afif", "target": "/beneficiary-profile"},
    {"source": "/beneficiary-request3", "target": "/beneficiary-profile"},
    {"source": "/registration-new-doctype", "target": "/beneficiary-profile"},
]
