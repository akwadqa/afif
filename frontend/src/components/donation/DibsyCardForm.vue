<template>
  <div class="card-form">
    <div class="field-label">
      <span>{{ t('donation.recurring.cardTitle') }}</span>
      <span class="required-star">*</span>
    </div>
    <p class="card-hint">{{ t('donation.recurring.cardHint') }}</p>

    <!-- The fields are Dibsy's iframes styled like ours, so the box tells donors who receives the card -->
    <section class="secure-box">
      <div class="secure-header">
        <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="w-4 h-4 shrink-0" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 1 0-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 0 0 2.25-2.25v-6.75a2.25 2.25 0 0 0-2.25-2.25H6.75a2.25 2.25 0 0 0-2.25 2.25v6.75a2.25 2.25 0 0 0 2.25 2.25Z" />
        </svg>
        <span>{{ t('donation.recurring.securedBy') }}</span>
      </div>
      <p class="secure-note">{{ t('donation.recurring.secureNote') }}</p>

      <p v-if="state === 'loading'" class="card-hint">{{ t('donation.recurring.loadingCard') }}</p>
      <p v-else-if="state === 'error'" class="error-text">{{ t('donation.recurring.cardLoadError') }}</p>

      <!-- Dibsy.JS mounts its iframes into these divs; they stay in the DOM while it loads -->
      <div v-show="state === 'ready'" class="card-fields">
        <div v-for="field in DIBSY_CARD_FIELDS" :key="field" class="field-group" :class="`field-${field}`">
          <span class="field-label-plain">{{ t(`donation.recurring.${field}`) }}</span>
          <div :id="`dibsy-${field}`" class="dibsy-field" />
          <p v-if="fieldErrors[field]" class="error-text">{{ fieldErrors[field] }}</p>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { useLanguage } from "@/composables/useLanguage"
import { DIBSY_CARD_FIELDS, loadDibsy } from "@/utils/dibsy"
import { onMounted, reactive, ref } from "vue"

const props = defineProps({
	publicKey: { type: String, required: true },
})

const { t } = useLanguage()
const state = ref("loading")
const fieldErrors = reactive({})
let dibsy = null

// Page CSS can't reach the inputs inside Dibsy's iframes; typography goes through createComponent
const COMPONENT_OPTIONS = {
	styles: {
		base: {
			color: "#141d23",
			fontSize: 16,
			fontWeight: 500,
			textAlign: "left",
		},
		invalid: { color: "#ba1a1a" },
	},
}

onMounted(async () => {
	try {
		const Dibsy = await loadDibsy()
		dibsy = await Dibsy(props.publicKey, { locale: "en_US" })
		for (const field of DIBSY_CARD_FIELDS) {
			const component = dibsy.createComponent(field, COMPONENT_OPTIONS)
			component.mount(`#dibsy-${field}`)
			component.addEventListener("change", (event) => {
				fieldErrors[field] = event.error && event.touched ? event.error : ""
			})
		}
		state.value = "ready"
	} catch (error) {
		console.error("Dibsy.JS failed to start", error)
		state.value = "error"
	}
})

// { token } on success, { error } otherwise; a new token is valid for 15 minutes, so use it at once
async function getToken() {
	if (state.value !== "ready")
		return { error: t("donation.recurring.cardLoadError") }
	const { token, error } = await dibsy.cardToken()
	if (error || !token) {
		const message = typeof error === "string" ? error : error?.message
		return { error: message || t("donation.recurring.cardError") }
	}
	return { token }
}

defineExpose({ getToken })
</script>

<style scoped>
.card-form {
  @apply flex flex-col items-stretch;
  gap: 12px;
}

.field-label {
  @apply flex items-center justify-start;
  gap: 2px;
  font-weight: 700;
  font-size: 16px;
  line-height: 20px;
  letter-spacing: 0.28px;
  color: #141d23;
}

.required-star {
  font-weight: 600;
  font-size: 14px;
  color: #ba1a1a;
}

.card-hint {
  font-weight: 500;
  font-size: 13px;
  letter-spacing: 0.28px;
  color: #6b7280;
}

.secure-box {
  @apply flex flex-col items-stretch;
  gap: 12px;
  padding: 16px;
  background: #ffffff;
  border: 1px solid #d6eefb;
  border-radius: 16px;
}

.secure-header {
  @apply flex items-center justify-start;
  gap: 6px;
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #34b0ee;
}

.secure-note {
  font-weight: 500;
  font-size: 13px;
  line-height: 18px;
  letter-spacing: 0.28px;
  color: #3e4850;
  text-align: start;
}

.card-fields {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.field-cardHolder,
.field-cardNumber {
  grid-column: span 2;
}

.field-group {
  @apply flex flex-col items-stretch;
  gap: 4px;
}

.field-label-plain {
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #3e4850;
  text-align: start;
}

/* Dibsy injects .dibsy-component into each mount div and toggles its state classes */
.dibsy-field :deep(.dibsy-component) {
  min-height: 46px;
  padding: 11px 16px;
  background: #f8fafc;
  border: 1px solid #f3f3f3;
  border-radius: 12px;
  transition: border-color 0.15s;
}

.dibsy-field :deep(.dibsy-component.has-focus) {
  border-color: #34b0ee;
}

.dibsy-field :deep(.dibsy-component.is-invalid) {
  border-color: #ba1a1a;
}

.error-text {
  @apply text-sm text-red-500;
}
</style>
