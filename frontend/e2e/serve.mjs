// Serves a built SPA for the e2e tests, the way Frappe does: assets under /assets/afif/frontend,
// every other path gets index.html. The API is mocked in the tests, so no bench is needed.
// Build into a bench-like copy, not into afif/public/frontend (tracked), and pass its folder:
//   E2E_DIST=/path/to/apps/afif/afif/public/frontend yarn e2e
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs"
import { createServer } from "node:http"
import path from "node:path"
import { fileURLToPath } from "node:url"

const here = path.dirname(fileURLToPath(import.meta.url))
const dist = path.resolve(
	process.env.E2E_DIST || path.join(here, "../../afif/public/frontend"),
)
const port = Number(process.argv[2] || 4173)
const ASSET_PREFIX = "/assets/afif/frontend/"
const TYPES = {
	".js": "text/javascript",
	".css": "text/css",
	".png": "image/png",
	".svg": "image/svg+xml",
	".woff2": "font/woff2",
	".woff": "font/woff",
	".map": "application/json",
}

// The Jinja boot block is filled in by Frappe; outside it, it would only be a broken script
const index = readFileSync(path.join(dist, "index.html"), "utf8").replace(
	/<script>\s*{% for[\s\S]*?<\/script>/,
	"",
)

createServer((request, response) => {
	const url = new URL(request.url, "http://localhost")
	if (url.pathname.startsWith(ASSET_PREFIX)) {
		const file = path.join(dist, url.pathname.slice(ASSET_PREFIX.length))
		if (file.startsWith(dist) && existsSync(file) && statSync(file).isFile()) {
			response.writeHead(200, {
				"Content-Type": TYPES[path.extname(file)] || "application/octet-stream",
			})
			createReadStream(file).pipe(response)
			return
		}
		response.writeHead(404).end()
		return
	}
	response
		.writeHead(200, { "Content-Type": "text/html; charset=utf-8" })
		.end(index)
}).listen(port, "127.0.0.1")
