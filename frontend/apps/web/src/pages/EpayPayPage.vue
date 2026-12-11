<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { formatPrice, safePayUrl, type EpayPaymentView } from '@24goods/shared'
import { api } from '../api'
import ScamNotice from '../components/ScamNotice.vue'
import { paidTarget, usePaidRedirect } from '../lib/paidRedirect'
import { useSiteStore } from '../stores/site'
import { toastError } from '../ui'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const view = ref<EpayPaymentView | null>(null)
const site = useSiteStore()
void site.load()
const no = computed(() => String(route.params.no ?? ''))
const failed = ref(false)
const busy = ref(false)
const qr = computed(() => view.value?.qr_svg ? `data:image/svg+xml;base64,${btoa(view.value.qr_svg)}` : '')
const done = computed(() => !!view.value && ['paid', 'delivered', 'completed'].includes(view.value.status))
const redirect = usePaidRedirect(done, no, router)
const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
// Only the shop's own hop link or Alipay's own QR host: never an upstream gateway domain.
const openUrl = computed(() => touch && view.value?.open_url ? safePayUrl(view.value.open_url, undefined, ['qr.alipay.com']) : null)
async function load() {
  if (busy.value) return
  busy.value = true
  try {
    view.value = await api.epayPay(no.value)
    failed.value = false
  } catch (e) {
    failed.value = true
    toastError(e)
  } finally { busy.value = false }
}
onMounted(() => void load())
const timer = setInterval(() => {
  if (!document.hidden && !done.value) void load()
}, 10000)
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="page">
    <van-nav-bar :title="t('epay.title')" left-arrow @click-left="router.push('/orders')" />
    <section class="card pad pay-card">
      <van-loading v-if="busy && !view" />
      <template v-if="view">
        <h2>{{ formatPrice(view.amount, view.currency, locale) }}</h2>
        <template v-if="done">
          <p>{{ t('pay.confirmed') }}</p>
          <p v-if="redirect.left.value !== null" class="muted redirect">
            {{ t('pay.openingOrder', { n: redirect.left.value }) }}
            <button type="button" class="stay" @click="redirect.stay">{{ t('pay.stayHere') }}</button>
          </p>
        </template>
        <p v-else-if="view.status === 'manual_review'">{{ t('pay.review') }}</p>
        <p v-else-if="view.expired">{{ t('pay.expired') }}</p>
        <template v-else>
          <ScamNotice :order-no="no" :amount="formatPrice(view.amount, view.currency, locale)" :store="site.headerName" />
          <img v-if="qr" :src="qr" :alt="t('pay.qrAlt')" width="240" height="240" />
          <p>{{ t('epay.scan') }}</p>
          <a v-if="openUrl" :href="openUrl" class="wallet-link" rel="noreferrer">{{ t('epay.openAlipay') }}</a>
          <p v-if="view.attempt_status === 'unknown'">{{ t('epay.unknown') }}</p>
          <p v-if="view.expires_at" class="muted">{{ t('epay.expires', { at: new Date(view.expires_at).toLocaleString(locale) }) }}</p>
        </template>
      </template>
      <p v-if="failed">{{ t('pay.loadFail') }}</p>
      <van-button v-if="!done" round block :loading="busy" @click="load">{{ t('epay.refresh') }}</van-button>
      <van-button round block :plain="!done" :type="done ? 'primary' : 'default'" @click="router.push(paidTarget(no))">{{ t('pay.viewOrder') }}</van-button>
    </section>
  </div>
</template>

<style scoped>
.pay-card {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin: 16px;
  padding: 24px 20px;
  text-align: center;
}
.pay-card h2 {
  margin: 0;
  font-size: clamp(2rem, 10vw, 2.75rem);
  line-height: 1.05;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}
.pay-card p {
  margin: 0;
  line-height: 1.5;
}
.pay-card img {
  align-self: center;
  max-width: 100%;
  height: auto;
  padding: 8px;
  background: #fff;
  border-radius: var(--radius-s);
}
.redirect {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 4px 8px;
}
.stay {
  min-height: 44px;
  padding: 0 8px;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-decoration: underline;
  cursor: pointer;
}
.wallet-link {
  display: block;
  min-height: 44px;
  padding: 12px;
  border: 1px solid var(--c-line);
  border-radius: var(--radius-s);
  font-weight: 600;
  color: inherit;
}
</style>
