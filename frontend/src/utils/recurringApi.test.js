import { afterEach, describe, expect, it, vi } from "vitest"
import {
	RecurringApiError,
	cancelRecurring,
	formatDate,
	getRecurring,
	payErrorKey,
	payRecurring,
} from "./recurringApi"

function respond(status, body) {
	return vi.fn().mockResolvedValue({
		ok: status >= 200 && status < 300,
		status,
		json: () =>
			body === undefined
				? Promise.reject(new Error("no body"))
				: Promise.resolve(body),
	})
}

describe("recurring manage API", () => {
	afterEach(() => {
		vi.unstubAllGlobals()
	})

	it("reads the view from gen_response's data", async () => {
		const fetch = respond(200, { message: "OK", data: { status: "Active" } })
		vi.stubGlobal("fetch", fetch)
		vi.stubGlobal("window", { csrf_token: "{{ csrf_token }}" })

		await expect(getRecurring("tok", "ar")).resolves.toEqual({
			status: "Active",
		})
		expect(fetch.mock.calls[0][0]).toBe(
			"/api/method/afif.donation_api.get_recurring?manage_token=tok&lang=ar",
		)
		expect(
			fetch.mock.calls[0][1].headers["X-Frappe-CSRF-Token"],
		).toBeUndefined()
	})

	it("posts cancel and pay with the token and the CSRF header when there is one", async () => {
		const fetch = respond(200, {
			message: "OK",
			data: { payment_url: "https://pay.test" },
		})
		vi.stubGlobal("fetch", fetch)
		vi.stubGlobal("window", { csrf_token: "abc" })

		await cancelRecurring("tok", "Moving", "en")
		await expect(payRecurring("tok", "en")).resolves.toEqual({
			payment_url: "https://pay.test",
		})

		const [cancelUrl, cancelOptions] = fetch.mock.calls[0]
		expect(cancelUrl).toBe("/api/method/afif.donation_api.cancel_recurring")
		expect(cancelOptions.method).toBe("POST")
		expect(JSON.parse(cancelOptions.body)).toEqual({
			manage_token: "tok",
			reason: "Moving",
			lang: "en",
		})
		expect(cancelOptions.headers["X-Frappe-CSRF-Token"]).toBe("abc")
		expect(fetch.mock.calls[1][0]).toBe(
			"/api/method/afif.donation_api.pay_recurring",
		)
	})

	it("throws the status, message and fresh view on an error", async () => {
		vi.stubGlobal(
			"fetch",
			respond(409, { message: "Nothing to pay", data: { status: "Active" } }),
		)
		vi.stubGlobal("window", {})

		const error = await payRecurring("tok", "en").catch((e) => e)

		expect(error).toBeInstanceOf(RecurringApiError)
		expect([error.status, error.message, error.data]).toEqual([
			409,
			"Nothing to pay",
			{ status: "Active" },
		])
	})

	it("copes with an error page that isn't JSON", async () => {
		vi.stubGlobal("fetch", respond(502))
		vi.stubGlobal("window", {})

		const error = await getRecurring("tok", "en").catch((e) => e)

		expect([error.status, error.data]).toEqual([502, null])
	})
})

describe("helpers", () => {
	it("formats dates like the messages", () => {
		expect(formatDate("2027-02-28")).toBe("28/02/2027")
		expect(formatDate(null)).toBe("")
	})

	it("maps payment errors to messages", () => {
		expect(payErrorKey(402)).toBe("cardDeclined")
		expect(payErrorKey(409)).toBe("cannotPayNow")
		expect(payErrorKey(429)).toBe("tooManyRequests")
		expect(payErrorKey(503)).toBe("gatewayUnavailable")
		for (const status of [404, 500, undefined]) {
			expect(payErrorKey(status)).toBe("somethingWrong")
		}
	})
})
