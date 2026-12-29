import { expect, test } from "@playwright/test"

const TOKEN = "a".repeat(32)

function view(overrides = {}) {
	return {
		status: "Active",
		project: "Water Wells",
		amount: 50,
		currency: "QAR",
		frequency: "Monthly",
		start_date: "2027-01-31",
		last_charge_date: "2027-01-31",
		next_charge_date: "2027-02-28",
		card: "VISA •••• 4242",
		retrying: false,
		can_pay: false,
		can_cancel: true,
		cancelled_at: null,
		...overrides,
	}
}

function json(route, status, body) {
	return route.fulfill({
		status,
		contentType: "application/json",
		body: JSON.stringify(body),
	})
}

// Mocks the backend: every other API call answers empty, the manage endpoints answer like gen_response
async function mockApi(page, { get, cancel, pay } = {}) {
	const calls = { cancel: [], pay: [] }
	await page.route("**/api/**", (route) => json(route, 200, { message: null }))
	await page.route(
		"**/api/method/afif.donation_api.get_recurring**",
		(route) =>
			get ? get(route) : json(route, 200, { message: "OK", data: view() }),
	)
	await page.route(
		"**/api/method/afif.donation_api.cancel_recurring",
		(route) => {
			calls.cancel.push(route.request().postDataJSON())
			return cancel
				? cancel(route)
				: json(route, 200, { message: "OK", data: view() })
		},
	)
	await page.route("**/api/method/afif.donation_api.pay_recurring", (route) => {
		calls.pay.push(route.request().postDataJSON())
		return pay ? pay(route) : json(route, 200, { message: "OK", data: {} })
	})
	return calls
}

async function inEnglish(page) {
	await page.addInitScript(() => localStorage.setItem("afif_lang", "en"))
}

test("a donor sees their donation and cancels it", async ({ page }) => {
	await inEnglish(page)
	const calls = await mockApi(page, {
		cancel: (route) =>
			json(route, 200, {
				message: "OK",
				data: view({
					status: "Cancelled",
					next_charge_date: null,
					can_cancel: false,
					cancelled_at: "2027-02-10",
				}),
			}),
	})

	await page.goto(`/recurring/${TOKEN}`)

	const card = page.getByTestId("recurring-manage")
	await expect(page.getByTestId("recurring-status")).toHaveText("Active")
	await expect(card).toContainText("Water Wells")
	await expect(card).toContainText("50 QAR")
	await expect(card).toContainText("28/02/2027")
	await expect(card).toContainText("VISA •••• 4242")

	await page.getByRole("button", { name: "Cancel recurring donation" }).click()
	await page
		.getByLabel("Reason for cancelling (optional)")
		.fill("Moving abroad")
	await page.getByRole("button", { name: "Yes, cancel it" }).click()

	await expect(page.getByTestId("recurring-status")).toHaveText("Cancelled")
	await expect(page.getByTestId("recurring-message")).toContainText(
		"cancelled on 10/02/2027",
	)
	await expect(
		page.getByRole("button", { name: "Cancel recurring donation" }),
	).toHaveCount(0)
	expect(calls.cancel).toEqual([
		{ manage_token: TOKEN, reason: "Moving abroad", lang: "en" },
	])
})

test("keeping the donation sends nothing", async ({ page }) => {
	await inEnglish(page)
	const calls = await mockApi(page)

	await page.goto(`/recurring/${TOKEN}`)
	await page.getByRole("button", { name: "Cancel recurring donation" }).click()
	await page.getByRole("button", { name: "Keep my donation" }).click()

	await expect(
		page.getByRole("button", { name: "Cancel recurring donation" }),
	).toBeVisible()
	expect(calls.cancel).toEqual([])
})

test("an unknown link shows not found", async ({ page }) => {
	await inEnglish(page)
	await mockApi(page, {
		get: (route) =>
			json(route, 404, { message: "Recurring donation not found", data: null }),
	})

	await page.goto("/recurring/unknown")

	await expect(
		page.getByRole("heading", { name: "We couldn't find this donation" }),
	).toBeVisible()
})

test("a retrying donation can be completed and goes to the payment page", async ({
	page,
}) => {
	await inEnglish(page)
	const calls = await mockApi(page, {
		get: (route) =>
			json(route, 200, {
				message: "OK",
				data: view({
					retrying: true,
					can_pay: true,
					next_charge_date: "2027-03-01",
				}),
			}),
		pay: (route) =>
			json(route, 200, {
				message: "OK",
				data: { payment_url: "http://127.0.0.1:4173/donate/success?ref=DN-1" },
			}),
	})

	await page.goto(`/recurring/${TOKEN}`)
	await expect(page.getByTestId("recurring-message")).toContainText(
		"try again on 01/03/2027",
	)
	await page.getByRole("button", { name: "Complete payment" }).click()

	await page.waitForURL("**/donate/success?ref=DN-1")
	expect(calls.pay).toEqual([{ manage_token: TOKEN, lang: "en" }])
})

test("a refused payment shows why and the fresh state", async ({ page }) => {
	await inEnglish(page)
	await mockApi(page, {
		get: (route) =>
			json(route, 200, {
				message: "OK",
				data: view({ retrying: true, can_pay: true }),
			}),
		pay: (route) =>
			json(route, 402, {
				message: "The card could not be charged.",
				data: view({
					status: "Failed",
					can_pay: false,
					can_cancel: false,
					next_charge_date: null,
				}),
			}),
	})

	await page.goto(`/recurring/${TOKEN}`)
	await page.getByRole("button", { name: "Complete payment" }).click()

	await expect(page.getByRole("alert")).toContainText(
		"The card could not be charged",
	)
	await expect(page.getByTestId("recurring-status")).toHaveText("Stopped")
	await expect(page.getByRole("link", { name: "Donate again" })).toBeVisible()
})

test("the page is in Arabic and right to left by default", async ({ page }) => {
	await mockApi(page)

	await page.goto(`/recurring/${TOKEN}`)

	await expect(page.getByTestId("recurring-manage")).toHaveAttribute(
		"dir",
		"rtl",
	)
	await expect(
		page.getByRole("heading", { name: "تبرعك الدوري" }),
	).toBeVisible()
	await expect(page.getByTestId("recurring-status")).toHaveText("فعّال")
})
