<template>
  <Teleport to="body">
    <div
      v-if="isOpen"
      class="donation-modal-overlay"
      role="dialog"
      aria-modal="true"
      @mousedown.self="handleClose"
    >
      <div class="donation-modal-wrapper" :style="{ paddingTop: dialogPaddingTop }" @mousedown.self="handleClose">
        <div class="donation-modal-content">
      <div class="donation-dialog" :dir="isRTL ? 'rtl' : 'ltr'">
        <div class="dialog-header">
          <h2 class="dialog-title">{{ t('donation.dialog.title') }}</h2>
          <button type="button" class="close-btn" :aria-label="t('donation.dialog.close')" @click="close">
            <svg xmlns="http://www.w3.org/2000/svg" class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <!-- Amount selection -->
        <div class="dialog-card">
          <div class="field-label">
            <span>{{ t('donation.amountLabel') }}</span>
            <span class="required-star">*</span>
          </div>

          <div v-if="presetAmounts.length" class="presets-row">
            <button
              v-for="preset in presetAmounts"
              :key="preset.amount"
              type="button"
              class="preset-btn"
              :class="{ active: donationAmount === preset.amount && !isCustomAmount }"
              @click="setPresetAmount(preset.amount)"
            >
              <template v-if="preset.label">
                <span class="preset-label">{{ preset.label }}</span>
                <span class="preset-amount">{{ preset.amount }} {{ t('donation.currency') }}</span>
              </template>
              <template v-else>{{ preset.amount }}</template>
            </button>
            <button type="button" class="preset-btn" :class="{ active: isCustomAmount }" @click="activateCustomAmount">
              {{ t('donation.customAmount') }}
            </button>
          </div>

          <div class="amount-field">
            <div class="field-label">
              <span>{{ t('donation.enterAmount') }}</span>
              <span class="required-star">*</span>
            </div>
            <input
              type="number"
              min="1"
              v-model.number="donationAmount"
              class="amount-input"
              :placeholder="t('donation.amountPlaceholder')"
              :disabled="!isCustomAmount"
            />
          </div>

          <span class="no-admin-fee-badge">{{ t('donation.noAdminFee') }}</span>
        </div>

        <!-- Holds the recurrence card's place while the settings load, so the form doesn't jump -->
        <div v-if="!recurringConfig.data && recurringConfig.loading" class="dialog-card frequency-loading" aria-hidden="true">
          <div class="field-label">
            <span>{{ t('donation.frequency.title') }}</span>
          </div>
          <div v-for="option in frequencyOptions" :key="option.value" class="frequency-placeholder" />
        </div>

        <!-- Recurrence: offered once recurring donations are enabled in Dibsy Settings -->
        <div v-else-if="recurringEnabled" class="dialog-card">
          <div class="field-label">
            <span>{{ t('donation.frequency.title') }}</span>
          </div>
          <div v-for="option in frequencyOptions" :key="option.value" class="frequency-row">
            <button type="button" class="frequency-toggle" @click="donationFrequency = option.value">
              <span class="radio-circle" :class="{ checked: donationFrequency === option.value }" />
              <span class="frequency-label">{{ t(`donation.frequency.${option.key}`) }}</span>
            </button>
            <p class="frequency-desc">{{ t(`donation.frequency.${option.key}Desc`) }}</p>
          </div>
        </div>

        <!-- Donor info + submit -->
        <div class="dialog-card">
          <div class="checkbox-container">
            <input id="dialog-anonymous" type="checkbox" v-model="donorForm.isAnonymous" class="custom-checkbox" />
            <label for="dialog-anonymous" class="checkbox-label">{{ t('donation.anonymousLabel') }}</label>
          </div>

          <div class="donor-fields">
            <!-- Required unless donating as a benefactor; stays editable either way -->
            <div class="field-group">
              <label class="field-label-plain">
                {{ t('donation.donorName') }}
                <span v-if="donorFieldsRequired || isRecurring" class="required-star">*</span>
              </label>
              <input
                type="text"
                v-model="donorForm.fullName"
                class="text-input"
                :required="donorFieldsRequired"
                :placeholder="t('donation.donorNamePlaceholder')"
              />
            </div>
            <div class="field-group">
              <label class="field-label-plain">
                {{ t('donation.donorPhone') }}
                <span v-if="donorFieldsRequired" class="required-star">*</span>
              </label>
              <input
                type="tel"
                inputmode="tel"
                v-model="donorForm.phone"
                class="text-input"
                :required="donorFieldsRequired"
                :placeholder="t('donation.donorPhonePlaceholder')"
              />
            </div>
            <div class="field-group">
              <label class="field-label-plain">
                {{ t('donation.donorEmail') }}
                <span v-if="donorFieldsRequired || isRecurring" class="required-star">*</span>
              </label>
              <input
                type="email"
                v-model="donorForm.email"
                class="text-input"
                :required="donorFieldsRequired"
                :placeholder="t('donation.donorEmailPlaceholder')"
              />
            </div>
          </div>

          <template v-if="isRecurring">
            <DibsyCardForm ref="cardForm" :public-key="recurringConfig.data.public_key" />

            <div class="checkbox-container consent">
              <input id="dialog-consent" type="checkbox" v-model="recurringConsent" class="custom-checkbox" />
              <label for="dialog-consent" class="checkbox-label">{{ consentText }}</label>
            </div>
          </template>

          <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>

          <button type="button" class="submit-btn" :disabled="!canSubmit || isSubmitting" @click="submitDonation">
            {{ isClosed ? t('donation.targetReached') : isSubmitting ? t('donation.submitting') : `${t('donation.confirmDonate')} ${donationAmount || 0} ${t('donation.currency')}` }}
          </button>

          <p class="license-text">{{ t('donation.licenseText') }}</p>
        </div>
      </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { reactive, ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { createResource } from 'frappe-ui'
import { useLanguage } from '@/composables/useLanguage'
import { useDonationDialog } from '@/composables/useDonationDialog'
import { validateDonor, validateRecurring, donorPayload } from '@/utils/donorValidation'
import {
  isProjectClosed,
  isProjectClosedError,
  isAmountExceedsRemainingError,
  getAmountExceedsMessage,
  recurringConfig,
  loadRecurringConfig,
  RECURRING_FREQUENCIES,
} from '@/data/donation'
import DibsyCardForm from '@/components/donation/DibsyCardForm.vue'

const { t, isRTL, currentLang } = useLanguage()
const { isOpen, activeProject, closeDonationDialog } = useDonationDialog()

const viewportWidth = ref(window.innerWidth)
function updateViewportWidth() {
  viewportWidth.value = window.innerWidth
}
function onKeydown(e) {
  if (e.key === 'Escape' && isOpen.value) closeDonationDialog()
}
onMounted(() => {
  window.addEventListener('resize', updateViewportWidth)
  window.addEventListener('keydown', onKeydown)
  // Fetched with the page rather than on open, so the recurrence card is usually there from the start
  loadRecurringConfig()
})
onUnmounted(() => {
  window.removeEventListener('resize', updateViewportWidth)
  window.removeEventListener('keydown', onKeydown)
})
const dialogPaddingTop = computed(() => (viewportWidth.value < 640 ? '24px' : '130px'))

// Admin-defined presets; a project without any only gets the custom amount input
const presetAmounts = computed(() => activeProject.value?.amounts || [])

const donationAmount = ref(0)
const isCustomAmount = ref(!presetAmounts.value.length)
const donationFrequency = ref('One-Time')
const errorMessage = ref('')
const recurringConsent = ref(false)
const cardForm = ref(null)
const isTokenizing = ref(false)
// Changes when the dialog closes, so a submission still waiting for its card token is dropped
let submission = 0

const frequencyOptions = ['One-Time', ...RECURRING_FREQUENCIES].map((value) => ({
  value,
  key: value === 'One-Time' ? 'oneTime' : value.toLowerCase(),
}))
const recurringEnabled = computed(() => !!recurringConfig.data?.enabled)
const isRecurring = computed(() => recurringEnabled.value && donationFrequency.value !== 'One-Time')
// The exact wording the donor agreed to is stored with the subscription
const consentText = computed(() =>
  t(`donation.recurring.consent.${donationFrequency.value}`).replace(
    '{amount}',
    `${donationAmount.value || 0} ${t('donation.currency')}`,
  ),
)

const donorForm = reactive({
  isAnonymous: false,
  fullName: '',
  phone: '',
  email: '',
})

function resetForm() {
  submission += 1
  donationAmount.value = 0
  isCustomAmount.value = !presetAmounts.value.length
  donationFrequency.value = 'One-Time'
  errorMessage.value = ''
  recurringConsent.value = false
  donorForm.isAnonymous = false
  donorForm.fullName = ''
  donorForm.phone = ''
  donorForm.email = ''
}

watch(isOpen, (open) => {
  if (open) {
    isCustomAmount.value = !presetAmounts.value.length
    loadRecurringConfig()
  } else resetForm()
})

function setPresetAmount(amount) {
  isCustomAmount.value = false
  donationAmount.value = amount
}

function activateCustomAmount() {
  isCustomAmount.value = true
  donationAmount.value = 0
}

function extractError(err) {
  if (err._server_messages) {
    try {
      const parsed = JSON.parse(err._server_messages)
      const first = typeof parsed[0] === 'string' ? JSON.parse(parsed[0]) : parsed[0]
      if (first.message) return first.message
    } catch { /* fall through */ }
  }
  if (err.messages?.length) {
    const msg = err.messages[0]
    return typeof msg === 'string' ? msg : msg.message || JSON.stringify(msg)
  }
  return err.message || err.exc_type || t('donation.submitError')
}

const createDonation = createResource({
  url: 'afif.donation_api.create_donation',
  onSuccess(data) {
    window.location.href = data.payment_url
  },
  onError(err) {
    if (isProjectClosedError(err)) {
      // Same object the card/detail page shows, so their Donate buttons switch to closed as well
      activeProject.value.status = 'Closed'
      errorMessage.value = t('donation.projectCompleted')
      return
    }
    if (isAmountExceedsRemainingError(err)) {
      errorMessage.value = getAmountExceedsMessage(err, t)
      return
    }
    errorMessage.value = extractError(err)
  },
})

const isClosed = computed(() => isProjectClosed(activeProject.value))

const canSubmit = computed(
  () => !!activeProject.value?.name && !isClosed.value && !!donationAmount.value && donationAmount.value > 0
)

const donorFieldsRequired = computed(() => !donorForm.isAnonymous)
const isSubmitting = computed(() => isTokenizing.value || createDonation.loading)

// The donor is correcting the amount, so the previous error no longer applies
watch(donationAmount, () => {
  errorMessage.value = ''
})

watch([donationFrequency, recurringConsent], () => {
  errorMessage.value = ''
})

// Toggling the benefactor option changes which donor fields are required, so drop any stale validation error
watch(() => donorForm.isAnonymous, () => {
  errorMessage.value = ''
})

async function submitDonation() {
  if (!canSubmit.value || isSubmitting.value) return
  const donorError =
    validateDonor(donorForm) ||
    (isRecurring.value ? validateRecurring({ ...donorForm, consent: recurringConsent.value }) : '')
  errorMessage.value = donorError ? t(donorError) : ''
  if (donorError) return

  const payload = {
    donation_project: activeProject.value.name,
    amount: donationAmount.value,
    ...donorPayload(donorForm),
  }
  if (isRecurring.value) {
    // Read before the wait: what is sent must be what the donor saw and agreed to
    Object.assign(payload, {
      frequency: donationFrequency.value,
      consent: 1,
      consent_text: consentText.value,
      lang: currentLang.value,
    })
    const currentSubmission = submission
    isTokenizing.value = true
    try {
      const { token, error } = await cardForm.value.getToken()
      if (submission !== currentSubmission) return
      if (error) {
        errorMessage.value = error
        return
      }
      payload.card_token = token
    } finally {
      isTokenizing.value = false
    }
  }
  createDonation.submit(payload)
}

function close() {
  closeDonationDialog()
}

function handleClose() {
  closeDonationDialog()
}
</script>

<style scoped>
.donation-dialog {
  @apply flex flex-col items-stretch;
  background: #ebf4ff;
  padding: 32px 20px;
  gap: 24px;
  animation: donation-dialog-in 0.35s cubic-bezier(0.16, 1, 0.3, 1);
}

@keyframes donation-dialog-in {
  from {
    opacity: 0;
    transform: scale(0.96) translateY(12px);
  }
  to {
    opacity: 1;
    transform: scale(1) translateY(0);
  }
}

@media (min-width: 640px) {
  .donation-dialog {
    padding: 50px 40px;
    gap: 30px;
  }
}

.dialog-header {
  @apply flex items-center;
  gap: 12px;
}

.dialog-title {
  @apply flex-1;
  font-weight: 700;
  font-size: 20px;
  line-height: 32px;
  text-align: start;
  color: #0570b6;
}

@media (min-width: 640px) {
  .dialog-title {
    font-size: 24px;
  }
}

.close-btn {
  @apply flex items-center justify-center shrink-0 w-7 h-7 rounded-full transition-colors hover:bg-white/60;
  color: #3e4850;
}

.dialog-card {
  @apply w-full flex flex-col items-stretch;
  background: #ffffff;
  border: 1px solid #f3f3f3;
  border-radius: 24px;
  padding: 24px 20px;
  gap: 16px;
}

@media (min-width: 640px) {
  .dialog-card {
    border-radius: 32px;
    padding: 40px;
  }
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

.presets-row {
  @apply flex flex-wrap items-center justify-center gap-2 sm:gap-3;
}

.preset-btn {
  @apply flex-1 flex flex-col items-center justify-center text-center transition-colors;
  gap: 2px;
  min-width: 62px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #e1e1e1;
  box-shadow: 0 0 4px rgba(201, 231, 244, 0.25);
  border-radius: 12px;
  font-weight: 600;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #141d23;
}

.preset-btn.active {
  background: #0570b6;
  border-color: #0570b6;
  color: #ffffff;
}

.preset-amount {
  font-weight: 500;
  font-size: 12px;
  opacity: 0.8;
}

@media (min-width: 640px) {
  .preset-btn {
    min-width: 70px;
    padding: 11px 16px;
  }
}

.amount-field {
  @apply flex flex-col items-stretch;
  gap: 16px;
}

.amount-input {
  @apply w-full outline-none transition-colors;
  padding: 11px 16px;
  background: #f8fafc;
  border: 1px solid #f3f3f3;
  border-radius: 12px;
  font-size: 16px;
  color: #141d23;
}

.amount-input:focus {
  border-color: #0570b6;
}

.amount-input:disabled {
  @apply opacity-70;
}

.text-left {
  text-align: left;
}

.no-admin-fee-badge {
  @apply self-center;
  padding: 12px 24px;
  background: #235977;
  border-radius: 57px;
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #ffffff;
}

.frequency-row {
  @apply flex flex-col items-start;
  gap: 8px;
}

.frequency-toggle {
  @apply flex items-center;
  gap: 12px;
}

.frequency-label {
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #141d23;
}

.radio-circle {
  @apply inline-block shrink-0;
  width: 20px;
  height: 20px;
  background: #ecf5fe;
  border: 1px solid #bdc8d1;
  border-radius: 19px;
  transition: background-color 0.15s, border-color 0.15s;
}

.radio-circle.checked {
  background: #0570b6;
  border-color: #0570b6;
  box-shadow: inset 0 0 0 3px #ecf5fe;
}

.frequency-desc {
  font-weight: 500;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #6b7280;
}

/* The height of one option: its label, the 8px gap and its description */
.frequency-placeholder {
  height: 48px;
  border-radius: 12px;
  background: #f3f4f6;
  @apply animate-pulse;
}

.checkbox-container {
  @apply flex items-center justify-start;
  gap: 12px;
}

.custom-checkbox {
  width: 20px;
  height: 20px;
  accent-color: #0570b6;
}

.checkbox-container.consent {
  @apply items-start;
}

.checkbox-label {
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #141d23;
}

.donor-fields {
  @apply flex flex-col items-stretch;
  gap: 20px;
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

.text-input {
  @apply w-full outline-none transition-colors;
  padding: 11px 16px;
  background: #f8fafc;
  border: 1px solid #f3f3f3;
  border-radius: 12px;
  font-size: 16px;
  color: #141d23;
}

.text-input:focus {
  border-color: #0570b6;
}

.error-text {
  @apply text-sm text-red-500;
}

.submit-btn {
  @apply w-full flex items-center justify-center transition-opacity;
  padding: 16px 20px;
  background: #00adef;
  border-radius: 12px;
  font-weight: 700;
  font-size: 14px;
  letter-spacing: 0.28px;
  color: #ffffff;
}

@media (min-width: 640px) {
  .submit-btn {
    padding: 20px 40px;
  }
}

.submit-btn:active {
  opacity: 0.9;
}

.submit-btn:disabled {
  @apply opacity-50 cursor-not-allowed;
}

.license-text {
  @apply text-center;
  font-weight: 700;
  font-size: 12px;
  line-height: 20px;
  letter-spacing: 0.28px;
  color: #6b7280;
}

.fade-slide-enter-active,
.fade-slide-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.fade-slide-enter-from,
.fade-slide-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>

<style>
/* Plain modal (no focus trap) rendered in body; z-index above the sticky navbar's z-50. */
.donation-modal-overlay {
  position: fixed;
  inset: 0;
  z-index: 60;
  overflow-y: auto;
  background: rgba(0, 0, 0, 0.4);
}
.donation-modal-wrapper {
  display: flex;
  min-height: 100%;
  flex-direction: column;
  align-items: center;
  padding: 24px 16px;
}
.donation-modal-content {
  width: 100%;
  max-width: 48rem;
  margin: 2rem 0;
  overflow: hidden;
  border-radius: 12px;
  background: #ebf4ff;
}
</style>
