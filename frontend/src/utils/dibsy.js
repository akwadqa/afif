// Dibsy.JS renders the card fields as Dibsy iframes and turns them into a card token,
// so card numbers never reach our servers. A Content Security Policy must allow cdn.dibsy.one.
export const DIBSY_JS_URL = "https://cdn.dibsy.one/js/dibsy-2.0.0.js"

// The four Dibsy.JS components, in the order the form shows them
export const DIBSY_CARD_FIELDS = [
	"cardHolder",
	"cardNumber",
	"expiryDate",
	"verificationCode",
]

let loading = null

// Loaded on demand, only when a donor picks a recurring donation
export function loadDibsy() {
	if (window.Dibsy) return Promise.resolve(window.Dibsy)
	if (!loading) {
		loading = new Promise((resolve, reject) => {
			const script = document.createElement("script")
			script.src = DIBSY_JS_URL
			script.async = true
			script.onload = () =>
				window.Dibsy
					? resolve(window.Dibsy)
					: reject(new Error("Dibsy.JS did not load"))
			script.onerror = () => reject(new Error("Dibsy.JS did not load"))
			document.head.appendChild(script)
		}).catch((error) => {
			// Let the next attempt try again, e.g. after a network blip
			loading = null
			throw error
		})
	}
	return loading
}
