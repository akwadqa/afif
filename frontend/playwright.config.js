import { defineConfig } from "@playwright/test"

const port = 4173

export default defineConfig({
	testDir: "./e2e",
	use: {
		baseURL: `http://127.0.0.1:${port}`,
		trace: "off",
	},
	webServer: {
		command: `node e2e/serve.mjs ${port}`,
		url: `http://127.0.0.1:${port}/`,
		reuseExistingServer: true,
	},
})
