<template>
  <!-- Own layout without analytics: the URL holds the donor's secret token -->
  <div class="flex flex-col min-h-screen">
    <AppNavBar />
    <main class="flex-1 flex items-start justify-center p-4 py-12" style="background: #EBF4FF;">
      <div class="manage-card" :dir="isRTL ? 'rtl' : 'ltr'" data-testid="recurring-manage">
        <div v-if="loading" class="py-10 text-center text-gray-500">{{ t('donation.manage.loading') }}</div>

        <template v-else-if="notFound">
          <h1 class="manage-title text-[#c94545]">{{ t('donation.manage.notFoundTitle') }}</h1>
          <p class="manage-message">{{ t('donation.manage.notFoundMessage') }}</p>
        </template>

        <template v-else-if="loadError">
          <p class="manage-message">{{ t('donation.manage.loadError') }}</p>
          <button type="button" class="action-btn action-btn-secondary" @click="load">{{ t('donation.manage.retry') }}</button>
        </template>

        <template v-else-if="view">
          <div class="flex flex-col items-center gap-3">
            <h1 class="manage-title">{{ t('donation.manage.title') }}</h1>
            <span class="status-badge" :class="`status-${statusClass}`" data-testid="recurring-status">
              {{ t(`donation.manage.status.${view.status}`) }}
            </span>
          </div>

          <div class="donation-summary">
            <div class="summary-row">
              <span>{{ t('donation.manage.project') }}</span>
              <span class="summary-value">{{ view.project }}</span>
            </div>
            <div class="summary-row">
              <span>{{ t('donation.manage.amount') }}</span>
              <span class="summary-value">{{ view.amount }} {{ view.currency || t('donation.currency') }}</span>
            </div>
            <div class="summary-row">
              <span>{{ t('donation.manage.frequency') }}</span>
              <span class="summary-value">{{ t(`donation.manage.frequencies.${view.frequency}`) }}</span>
            </div>
            <div v-if="view.start_date" class="summary-row">
              <span>{{ t('donation.manage.startDate') }}</span>
              <span class="summary-value">{{ formatDate(view.start_date) }}</span>
            </div>
            <div v-if="view.last_charge_date" class="summary-row">
              <span>{{ t('donation.manage.lastCharge') }}</span>
              <span class="summary-value">{{ formatDate(view.last_charge_date) }}</span>
            </div>
            <div v-if="view.next_charge_date" class="summary-row">
              <span>{{ t('donation.manage.nextCharge') }}</span>
              <span class="summary-value">{{ formatDate(view.next_charge_date) }}</span>
            </div>
            <div v-if="view.card" class="summary-row">
              <span>{{ t('donation.manage.card') }}</span>
              <span class="summary-value" dir="ltr">{{ view.card }}</span>
            </div>
          </div>

          <p v-if="stateMessage" class="manage-message" data-testid="recurring-message">{{ stateMessage }}</p>
          <p v-if="errorMessage" class="error-message" role="alert">{{ errorMessage }}</p>

          <div class="actions-col">
            <button
              v-if="view.can_pay"
              type="button"
              class="action-btn action-btn-primary"
              :disabled="busy"
              @click="pay"
            >
              {{ paying ? t('donation.manage.paying') : t('donation.manage.pay') }}
            </button>

            <template v-if="view.can_cancel">
              <button
                v-if="!confirmingCancel"
                type="button"
                class="action-btn action-btn-secondary"
                :disabled="busy"
                @click="confirmingCancel = true"
              >
                {{ t('donation.manage.cancel') }}
              </button>

              <div v-else class="cancel-panel">
                <h2 class="font-semibold text-gray-800">{{ t('donation.manage.cancelConfirmTitle') }}</h2>
                <p class="text-sm text-gray-600">{{ t('donation.manage.cancelConfirmMessage') }}</p>
                <label class="text-sm text-gray-600 flex flex-col gap-1">
                  {{ t('donation.manage.cancelReason') }}
                  <textarea v-model="cancelReason" rows="2" maxlength="500" class="reason-input" />
                </label>
                <button type="button" class="action-btn action-btn-danger" :disabled="busy" @click="cancel">
                  {{ cancelling ? t('donation.manage.cancelling') : t('donation.manage.confirmCancel') }}
                </button>
                <button type="button" class="action-btn action-btn-secondary" :disabled="busy" @click="confirmingCancel = false">
                  {{ t('donation.manage.keep') }}
                </button>
              </div>
            </template>

            <router-link v-if="view.status === 'Failed'" to="/donate" class="action-btn action-btn-primary">
              {{ t('donation.manage.donateAgain') }}
            </router-link>
          </div>
        </template>
      </div>
    </main>
    <AppFooter />
  </div>
</template>

<script setup>
import AppFooter from "@/components/footer/AppFooter.vue"
import AppNavBar from "@/components/navbar/AppNavBar.vue"
import { useLanguage } from "@/composables/useLanguage"
import {
	cancelRecurring,
	formatDate,
	getRecurring,
	payErrorKey,
	payRecurring,
} from "@/utils/recurringApi"
import { computed, onMounted, ref, watch } from "vue"
import { useRoute } from "vue-router"

const { t, isRTL, currentLang } = useLanguage()
const route = useRoute()
const token = computed(() => String(route.params.token || ""))

const loading = ref(true)
const notFound = ref(false)
const loadError = ref(false)
const view = ref(null)
const errorMessage = ref("")
const confirmingCancel = ref(false)
const cancelReason = ref("")
const cancelling = ref(false)
const paying = ref(false)
const busy = computed(() => cancelling.value || paying.value)

const statusClass = computed(() =>
	(view.value?.status || "").toLowerCase().replace(" ", "-"),
)

const stateMessage = computed(() => {
	const current = view.value
	if (!current) return ""
	if (current.status === "Pending Setup")
		return t("donation.manage.pendingSetupMessage")
	if (current.status === "Failed") return t("donation.manage.failedMessage")
	if (current.status === "Cancelled") {
		return t("donation.manage.cancelledMessage").replace(
			"{date}",
			formatDate(current.cancelled_at),
		)
	}
	if (current.retrying) {
		return t("donation.manage.retryingMessage").replace(
			"{date}",
			formatDate(current.next_charge_date),
		)
	}
	return ""
})

async function load() {
	loading.value = true
	loadError.value = false
	try {
		view.value = await getRecurring(token.value, currentLang.value)
	} catch (error) {
		if (error.status === 404) notFound.value = true
		else loadError.value = true
	} finally {
		loading.value = false
	}
}

async function cancel() {
	cancelling.value = true
	errorMessage.value = ""
	try {
		view.value = await cancelRecurring(
			token.value,
			cancelReason.value.trim(),
			currentLang.value,
		)
		confirmingCancel.value = false
	} catch {
		errorMessage.value = t("donation.manage.cancelError")
	} finally {
		cancelling.value = false
	}
}

async function pay() {
	paying.value = true
	errorMessage.value = ""
	try {
		const { payment_url: paymentUrl } = await payRecurring(
			token.value,
			currentLang.value,
		)
		window.location.href = paymentUrl
	} catch (error) {
		if (error.data) view.value = error.data
		errorMessage.value = t(
			`donation.manage.errors.${payErrorKey(error.status)}`,
		)
		paying.value = false
	}
}

onMounted(load)
// The project title comes localized from the server
watch(currentLang, () => {
	if (view.value) load()
})
</script>

<style scoped>
.manage-card {
  @apply w-full flex flex-col items-stretch;
  max-width: 640px;
  background: #ffffff;
  border-radius: 32px;
  padding: 32px 24px;
  gap: 24px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25);
}

@media (min-width: 640px) {
  .manage-card {
    padding: 44px 56px;
  }
}

.manage-title {
  @apply text-center;
  font-weight: 500;
  font-size: 26px;
  line-height: 1.25;
  color: #1f2937;
}

.manage-message {
  @apply text-center;
  font-size: 16px;
  line-height: 1.55;
  color: #3e4850;
}

.error-message {
  @apply text-center text-sm;
  color: #c94545;
}

.status-badge {
  @apply rounded-full px-4 py-1 text-sm font-semibold;
}

.status-active {
  background: #e7f6ec;
  color: #14903a;
}

.status-pending-setup {
  background: #fef3c7;
  color: #b45309;
}

.status-failed {
  background: #fde8e8;
  color: #c94545;
}

.status-cancelled {
  background: #f1f5f9;
  color: #475569;
}

.donation-summary {
  @apply w-full bg-gray-50 rounded-xl p-4 text-sm text-gray-600 space-y-2;
}

.summary-row {
  @apply flex justify-between gap-4;
}

.summary-value {
  @apply font-semibold text-gray-800 text-end;
}

.actions-col {
  @apply w-full flex flex-col items-stretch;
  gap: 12px;
}

.cancel-panel {
  @apply flex flex-col rounded-xl border border-gray-200 p-4;
  gap: 12px;
}

.reason-input {
  @apply w-full rounded-lg border border-gray-300 p-2 text-gray-800;
}

.action-btn {
  @apply w-full flex items-center justify-center transition-opacity hover:opacity-90 disabled:opacity-60;
  height: 52px;
  border-radius: 12px;
  font-weight: 700;
  font-size: 16px;
  gap: 8px;
}

.action-btn-primary {
  background: #34b0ee;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.25);
  color: #ffffff;
}

.action-btn-secondary {
  background: #ffffff;
  border: 1px solid #d3d3d3;
  color: #0284c7;
}

.action-btn-danger {
  background: #c94545;
  color: #ffffff;
}
</style>
