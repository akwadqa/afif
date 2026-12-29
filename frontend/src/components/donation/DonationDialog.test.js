// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest"
import { createApp, h, nextTick, reactive, ref } from "vue"

const submit = vi.fn()
const isOpen = ref(false)
const activeProject = ref({ name: "PRJ-1", status: "Open", amounts: [] })
let finishTokenizing
const recurringConfig = reactive({
	data: { enabled: true, public_key: "pk_test" },
	loading: false,
})
const loadRecurringConfig = vi.fn()

vi.mock("frappe-ui", () => ({
	createResource: () => ({ submit, loading: false }),
}))
vi.mock("@/composables/useLanguage", () => ({
	useLanguage: () => ({
		t: (key) =>
			key.startsWith("donation.recurring.consent.") ? `${key} {amount}` : key,
		isRTL: ref(false),
		currentLang: ref("en"),
	}),
}))
vi.mock("@/composables/useDonationDialog", () => ({
	useDonationDialog: () => ({
		isOpen,
		activeProject,
		closeDonationDialog: () => {
			isOpen.value = false
		},
	}),
}))
vi.mock("@/data/donation", () => ({
	isProjectClosed: () => false,
	isProjectClosedError: () => false,
	isAmountExceedsRemainingError: () => false,
	getAmountExceedsMessage: () => "",
	recurringConfig,
	loadRecurringConfig,
	RECURRING_FREQUENCIES: ["Weekly", "Monthly", "Annual"],
}))
vi.mock("@/components/donation/DibsyCardForm.vue", () => ({
	default: {
		setup(_props, { expose }) {
			expose({
				getToken: () =>
					new Promise((resolve) => {
						finishTokenizing = () => resolve({ token: "tk_1" })
					}),
			})
			return () => h("div")
		},
	},
}))

const { default: DonationDialog } = await import("./DonationDialog.vue")

const find = (selector) => document.querySelector(selector)

async function type(input, value) {
	input.value = value
	input.dispatchEvent(new Event("input"))
	await nextTick()
}

async function submitMonthly() {
	isOpen.value = true
	await nextTick()
	await type(find(".amount-input"), "500")
	document.querySelectorAll(".frequency-toggle")[2].click()
	await nextTick()
	const [name, phone, email] = document.querySelectorAll(".text-input")
	await type(name, "Test Donor")
	await type(phone, "55512345")
	await type(email, "donor@example.com")
	find("#dialog-consent").click()
	await nextTick()
	find(".submit-btn").click()
	await nextTick()
}

async function tokenized() {
	finishTokenizing()
	await new Promise((resolve) => setTimeout(resolve))
}

describe("submitting a recurring donation", () => {
	createApp(DonationDialog).mount(document.createElement("div"))

	beforeEach(async () => {
		isOpen.value = false
		await nextTick()
		submit.mockClear()
	})

	it("sends what the donor agreed to, even if the amount is edited while the card is processed", async () => {
		await submitMonthly()
		await type(find(".amount-input"), "50")
		await tokenized()

		expect(submit).toHaveBeenCalledOnce()
		expect(submit.mock.calls[0][0]).toMatchObject({
			amount: 500,
			frequency: "Monthly",
			card_token: "tk_1",
			consent: 1,
			consent_text: "donation.recurring.consent.Monthly 500 donation.currency",
		})
	})

	it("sends nothing when the dialog is closed while the card is processed", async () => {
		await submitMonthly()
		window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }))
		await nextTick()
		await tokenized()

		expect(submit).not.toHaveBeenCalled()
	})

	it("sends nothing from the earlier attempt when the dialog is opened again", async () => {
		await submitMonthly()
		isOpen.value = false
		await nextTick()
		isOpen.value = true
		await nextTick()
		await tokenized()

		expect(submit).not.toHaveBeenCalled()
	})
})

describe("showing the donation type", () => {
	it("loads the recurring settings with the page, before the dialog opens", () => {
		loadRecurringConfig.mockClear()
		const app = createApp(DonationDialog)
		app.mount(document.createElement("div"))
		app.unmount()

		expect(loadRecurringConfig).toHaveBeenCalledOnce()
	})

	it("keeps the place of the donation type while the settings load", async () => {
		const loaded = recurringConfig.data
		recurringConfig.data = null
		recurringConfig.loading = true
		isOpen.value = true
		await nextTick()

		expect(document.querySelectorAll(".frequency-placeholder")).toHaveLength(4)
		expect(document.querySelectorAll(".frequency-toggle")).toHaveLength(0)

		recurringConfig.data = loaded
		recurringConfig.loading = false
		await nextTick()

		expect(document.querySelectorAll(".frequency-placeholder")).toHaveLength(0)
		expect(document.querySelectorAll(".frequency-toggle")).toHaveLength(4)
		isOpen.value = false
		await nextTick()
	})
})
