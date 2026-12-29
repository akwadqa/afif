// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"

async function freshModule() {
	vi.resetModules()
	return import("./dibsy")
}

function lastScript() {
	const scripts = document.head.querySelectorAll("script")
	return scripts[scripts.length - 1]
}

describe("loadDibsy", () => {
	afterEach(() => {
		window.Dibsy = undefined
		document.head.innerHTML = ""
	})

	it("adds the Dibsy.JS script once and resolves with the global", async () => {
		const { loadDibsy, DIBSY_JS_URL } = await freshModule()

		const first = loadDibsy()
		const second = loadDibsy()
		expect(document.head.querySelectorAll("script")).toHaveLength(1)
		expect(lastScript().src).toBe(DIBSY_JS_URL)

		window.Dibsy = vi.fn()
		lastScript().onload()

		await expect(first).resolves.toBe(window.Dibsy)
		await expect(second).resolves.toBe(window.Dibsy)
	})

	it("reuses an already loaded Dibsy.JS", async () => {
		const { loadDibsy } = await freshModule()
		window.Dibsy = vi.fn()

		await expect(loadDibsy()).resolves.toBe(window.Dibsy)
		expect(document.head.querySelectorAll("script")).toHaveLength(0)
	})

	it("retries after a failed load", async () => {
		const { loadDibsy } = await freshModule()

		const failed = loadDibsy()
		lastScript().onerror()
		await expect(failed).rejects.toThrow("Dibsy.JS did not load")

		loadDibsy()
		expect(document.head.querySelectorAll("script")).toHaveLength(2)
	})
})
