import { describe, expect, it } from "vitest"
import { validateRecurring } from "./donorValidation"

describe("validateRecurring", () => {
	const valid = { fullName: "Donor", email: "donor@example.com", consent: true }

	it("accepts a named donor who agreed", () => {
		expect(validateRecurring(valid)).toBe("")
	})

	it("needs a name and an email, even for a benefactor", () => {
		expect(validateRecurring({ ...valid, fullName: " " })).toBe(
			"donation.recurring.nameEmailRequired",
		)
		expect(validateRecurring({ ...valid, email: "" })).toBe(
			"donation.recurring.nameEmailRequired",
		)
	})

	it("needs consent", () => {
		expect(validateRecurring({ ...valid, consent: false })).toBe(
			"donation.recurring.consentRequired",
		)
	})
})
