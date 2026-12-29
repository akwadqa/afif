// Guest endpoints of the donor's manage page (/recurring/<token>). They answer through
// gen_response: { message, data } with the HTTP status, which frappe-ui resources don't read.
const METHOD_URL = "/api/method/afif.donation_api."

export class RecurringApiError extends Error {
	constructor(status, message, data) {
		super(message || `Request failed with status ${status}`)
		this.status = status
		this.data = data
	}
}

function headers(withBody) {
	const result = { Accept: "application/json" }
	if (withBody) result["Content-Type"] = "application/json"
	if (window.csrf_token && window.csrf_token !== "{{ csrf_token }}") {
		result["X-Frappe-CSRF-Token"] = window.csrf_token
	}
	return result
}

async function parse(response) {
	let body = {}
	try {
		body = await response.json()
	} catch {
		// A proxy error page or an empty body: the status is enough
	}
	if (!response.ok) {
		throw new RecurringApiError(
			response.status,
			body.message,
			body.data ?? null,
		)
	}
	return body.data
}

function post(method, payload) {
	return fetch(`${METHOD_URL}${method}`, {
		method: "POST",
		headers: headers(true),
		body: JSON.stringify(payload),
	}).then(parse)
}

export function getRecurring(token, lang) {
	const query = new URLSearchParams({ manage_token: token, lang })
	return fetch(`${METHOD_URL}get_recurring?${query}`, {
		headers: headers(false),
	}).then(parse)
}

export function cancelRecurring(token, reason, lang) {
	return post("cancel_recurring", {
		manage_token: token,
		reason: reason || "",
		lang,
	})
}

export function payRecurring(token, lang) {
	return post("pay_recurring", { manage_token: token, lang })
}

// "2027-02-28" -> "28/02/2027", the format of the reminders and receipts
export function formatDate(isoDate) {
	if (!isoDate) return ""
	const [year, month, day] = isoDate.split("-")
	return `${day}/${month}/${year}`
}

// The translation key of a payment error, by the HTTP status the endpoint answered with
export function payErrorKey(status) {
	if (status === 402) return "cardDeclined"
	if (status === 409) return "cannotPayNow"
	if (status === 429) return "tooManyRequests"
	if (status === 503) return "gatewayUnavailable"
	return "somethingWrong"
}
