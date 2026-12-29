// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { createApp, nextTick } from "vue"

const loadDibsy = vi.fn()

vi.mock("@/composables/useLanguage", () => ({
	useLanguage: () => ({ t: (key) => key }),
}))
vi.mock("@/utils/dibsy", () => ({
	DIBSY_CARD_FIELDS: [
		"cardHolder",
		"cardNumber",
		"expiryDate",
		"verificationCode",
	],
	loadDibsy,
}))
vi.spyOn(console, "error").mockImplementation(() => {})

const { default: DibsyCardForm } = await import("./DibsyCardForm.vue")

let app

function mount() {
	const root = document.createElement("div")
	document.body.appendChild(root)
	app = createApp(DibsyCardForm, { publicKey: "pk_test" })
	app.mount(root)
}

const secureText = () =>
	document.querySelector(".secure-box")?.textContent ?? ""

afterEach(() => {
	app.unmount()
	document.body.innerHTML = ""
})

describe("DibsyCardForm", () => {
	it("tells donors the card goes to Dibsy while the fields are still loading", async () => {
		loadDibsy.mockReturnValue(new Promise(() => {}))
		mount()
		await nextTick()

		expect(secureText()).toContain("donation.recurring.securedBy")
		expect(secureText()).toContain("donation.recurring.secureNote")
		expect(secureText()).toContain("donation.recurring.loadingCard")
	})

	it("keeps the notice when Dibsy.JS fails to load", async () => {
		loadDibsy.mockRejectedValue(new Error("Dibsy.JS did not load"))
		mount()
		await vi.waitFor(() =>
			expect(secureText()).toContain("donation.recurring.cardLoadError"),
		)

		expect(secureText()).toContain("donation.recurring.secureNote")
	})
})
