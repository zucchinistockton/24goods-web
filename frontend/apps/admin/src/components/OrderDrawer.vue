<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import type { UploadRequestOptions } from 'element-plus'
import {
  compareAmount,
  compressImage,
  cryptoChannelLabel,
  isApiError,
  isCryptoChannel,
  copyText,
  formatCountdown,
  formatDateTime,
  formatRelative,
  formatMoney,
  imageExtension,
  isValidAmount,
  multiplyAmount,
  normalizeAmount,
  safeAssetUrl,
  usePasteImage,
  visibleEmail,
  type Attachment,
  type Order,
} from '@24goods/shared'
import { api, apiV4 } from '../api'
import type { AdminOrderDetailV4 as AdminOrderDetailBase, HoldAction, SiblingOrder } from '../api-v4'
import type { OrderV5Fields } from '../api-v5'
import { isValidRefundReference } from '../lib/afterSales'
import { useAuthStore } from '../stores/auth'
import { marginMinor, minorToYuan, yuanToMinor } from '../lib/money'
import CloseOrderDialog from './CloseOrderDialog.vue'
import { buildBuyerTemplate, clockTime, htmlToText } from '../lib/orderText'
import OrderStatusTag from './OrderStatusTag.vue'
import SmsOrderInfo from './SmsOrderInfo.vue'
import DirectJobLive from './DirectJobLive.vue'
import SupportSessionBox from './SupportSessionBox.vue'
import { confirmBox, toastError, toastOk } from '../ui'
import { client } from '../api'

type AdminOrderDetail = AdminOrderDetailBase & Partial<OrderV5Fields>
const props = defineProps<{ orderId: string | null }>()
const emit = defineEmits<{ close: []; updated: [o: Order] }>()
const { t, te, locale } = useI18n()
function channelLabel(c: string): string {
  return te(`payChannel.${c}`) ? t(`payChannel.${c}`) : cryptoChannelLabel(c, locale.value) ?? c
}

const order = ref<AdminOrderDetail | null>(null)
const loading = ref(false)
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => (tick = setInterval(() => (now.value = Date.now()), 15_000)))
onBeforeUnmount(() => tick && clearInterval(tick))
const deliveredAgo = computed(() => (order.value?.delivered_at ? `${t('orders.deliveredAt', { time: clockTime(order.value.delivered_at, locale.value) })} · ${formatRelative(order.value.delivered_at, locale.value, now.value)}` : ''))
const autoConfirm = computed(() => {
  const o = order.value
  if (!o?.auto_confirm_at || o.status !== 'delivered') return null
  if (o.after_sales && (o.after_sales.status === 'open' || o.after_sales.status === 'processing')) return t('orders.autoConfirmPaused')
  return formatCountdown(o.auto_confirm_at, now.value) ?? t('orders.autoConfirmDue')
})
// ---- v9 §1.3: staff resolve an attempt whose outcome is unknown ("no charge exists") ----
const resolveDlg = ref(false)
const resolveId = ref('')
const resolveNote = ref('')
const resolveBusy = ref(false)
function openResolve(id: string) {
  resolveId.value = id
  resolveNote.value = ''
  resolveDlg.value = true
}
async function submitResolve() {
  if (resolveBusy.value || resolveNote.value.trim().length < 10) return
  resolveBusy.value = true
  try {
    await client.post(`/admin/payment-attempts/${encodeURIComponent(resolveId.value)}/resolve`, {
      outcome: 'not_paid',
      note: resolveNote.value.trim(),
    })
    resolveDlg.value = false
    toastOk(t('orders.unknownAttempt.done'))
    if (order.value) await load(order.value.id)
  } catch (e) {
    toastError(e)
  } finally {
    resolveBusy.value = false
  }
}
async function copyDelivery() {
  const text = order.value?.manual_delivery?.text
  if (text) toastCopy(await copyText(text))
}
async function copyBuyerMessage() {
  const o = order.value
  if (!o?.manual_delivery) return
  const di = o.delivery_info
  const text = buildBuyerTemplate({
    orderNo: o.order_no,
    title: o.title,
    content: o.manual_delivery.text ?? "",
    usage: htmlToText(di?.usage_html),
    redeemUrl: di?.redeem_url,
    afterSalesUntil: o.after_sales_until,
    labels: {
      order: t('orders.tpl.order'),
      item: t('orders.tpl.item'),
      content: t('orders.tpl.content'),
      usage: t('orders.tpl.usage'),
      redeem: t('orders.tpl.redeem'),
      afterSales: t('orders.tpl.afterSales'),
      thanks: t('orders.tpl.thanks'),
    },
    formatDate: (iso) => formatDateTime(iso, locale.value),
  })
  toastCopy(await copyText(text))
}
function toastCopy(ok: boolean) {
  if (ok) toastOk(t('common.copied'))
  else toastError(new Error('copy'))
}
const floorUnit = ref<string | null>(null)

async function load(id: string) {
  loading.value = true
  floorUnit.value = null
  try {
    order.value = await apiV4.orders.get(id)
    void resolveFloor(order.value)
    void loadSiblings(order.value)
  } catch (e) {
    toastError(e)
  } finally {
    loading.value = false
  }
}
watch(
  () => props.orderId,
  (id) => {
    order.value = null
    if (id) void load(id)
  },
  { immediate: true },
)

/** Floor price per unit: from the (optional) detail field, else looked up from the product list. */
async function resolveFloor(o: AdminOrderDetail) {
  if (o.floor_price) {
    floorUnit.value = o.floor_price
    return
  }
  if (!o.product_id) return
  try {
    const r = await api.products.list({ q: o.title, page: 1, page_size: 50 })
    floorUnit.value = r.items.find((p) => p.id === o.product_id)?.floor_price ?? null
  } catch {
    floorUnit.value = null
  }
}
const floorTotal = computed(() => (floorUnit.value && order.value ? multiplyAmount(floorUnit.value, order.value.qty) : null))
const yuanMinor = (m: number | null | undefined) => (m == null ? null : minorToYuan(m))
/** Net of discount and reseller markup, minus staff-only cost (cost_minor is the order's total cost). */
const netMargin = computed(() => {
  const o = order.value
  if (!o || o.cost_minor == null) return null
  const sub = yuanToMinor(o.subtotal ?? o.amount)
  if (sub === null) return null
  return marginMinor(sub - (o.discount_minor ?? 0) - (o.reseller_markup_minor ?? 0), o.cost_minor)
})
const money = (a: string | null | undefined) => formatMoney(a, order.value?.currency ?? 'CNY', locale.value)

/** Merge an action result (Order) into the loaded detail, keeping buyer + events, then refetch events. */
function applyUpdate(o: Order) {
  if (order.value) order.value = { ...order.value, ...(o as Partial<typeof order.value>) }
  emit('updated', o)
  if (props.orderId) void load(props.orderId)
}

// ---- change price ----
const priceDlg = ref(false)
const price = reactive({ amount: '', reason: '', removeMarkup: false, busy: false, error: '' })
const hasMarkup = computed(() => (order.value?.reseller_markup_minor ?? 0) > 0)
/** Live preview mirroring the server: promo dropped, a discount comes out of the markup first
 * (base = current subtotal − markup), fee rounded up. */
const preview = computed(() => {
  const o = order.value
  const sub = isValidAmount(price.amount) ? yuanToMinor(normalizeAmount(price.amount)) : null
  if (!o || sub === null) return null
  const oldMarkup = o.reseller_markup_minor ?? 0
  const base = (yuanToMinor(o.subtotal) ?? 0) - oldMarkup
  const markup = price.removeMarkup ? 0 : Math.max(0, Math.min(oldMarkup, sub - base))
  const permille = Math.round((parseFloat(o.fee_rate ?? '0') || 0) * 10)
  const fee = Math.ceil((sub * permille) / 1000)
  return { subtotal: sub, markup, fee, total: sub + fee }
})
const currentBreakdown = computed(() => {
  const o = order.value
  if (!o) return null
  return {
    subtotal: yuanToMinor(o.subtotal ?? o.amount) ?? 0,
    discount: o.discount_minor ?? 0,
    markup: o.reseller_markup_minor ?? 0,
    fee: yuanToMinor(o.fee ?? '0') ?? 0,
    total: yuanToMinor(o.amount) ?? 0,
  }
})
const moneyMinor = (m: number) => money(minorToYuan(m))
function openPrice() {
  price.amount = order.value?.subtotal ?? order.value?.amount ?? ''
  price.removeMarkup = false
  price.reason = ''
  price.error = ''
  priceDlg.value = true
}
async function submitPrice() {
  const o = order.value
  if (!o || price.busy) return
  if (!isValidAmount(price.amount)) {
    price.error = t('products.v.priceInvalid')
    return
  }
  if (floorTotal.value && compareAmount(price.amount, floorTotal.value) === -1) {
    price.error = t('orders.belowFloor')
    return
  }
  if (!price.reason.trim()) {
    price.error = t('orders.reasonRequired')
    return
  }
  price.busy = true
  const args = [o.id, normalizeAmount(price.amount)!, price.reason.trim(), price.removeMarkup] as const
  try {
    let updated: Order
    try {
      updated = await api.orders.changePrice(...args)
    } catch (e) {
      // ADR-058 (issue #131): the buyer may be paying the current price right now; a payment of
      // the old price would then be held for review. Ask once, then send the confirmation.
      if (!isApiError(e) || e.code !== 'reprice_open_payment') throw e
      if (!(await confirmBox(t('errors.reprice_open_payment'), t('orders.changePrice')))) return
      updated = await api.orders.changePrice(...args, true)
    }
    applyUpdate(updated)
    toastOk(t('orders.priceChanged'))
    priceDlg.value = false
  } catch (e) {
    toastError(e)
  } finally {
    price.busy = false
  }
}

// ---- manual deliver ----
const deliverDlg = ref(false)
const deliver = reactive({ text: '', attachment: null as Attachment | null, uploading: false, busy: false, error: '' })
function openDeliver() {
  deliver.text = ''
  deliver.attachment = null
  deliver.error = ''
  deliverDlg.value = true
}
function uploadAttachment(opt: UploadRequestOptions) {
  return uploadDeliverFile(opt.file)
}
usePasteImage(window, (files) => void uploadDeliverFile(files[0]), deliverDlg)
async function uploadDeliverFile(file: File) {
  if (deliver.uploading) return
  deliver.uploading = true
  try {
    const c = await compressImage(file)
    deliver.attachment = await api.upload(c.blob, { kind: 'image', filename: `delivery.${imageExtension(c.blob.type || file.type)}` })
  } catch (e) {
    toastError(e)
  } finally {
    deliver.uploading = false
  }
}
async function submitDeliver() {
  const o = order.value
  if (!o || deliver.busy) return
  if (!deliver.text.trim()) {
    deliver.error = t('orders.textRequired')
    return
  }
  deliver.busy = true
  try {
    applyUpdate(await api.orders.deliver(o.id, deliver.text.trim(), deliver.attachment?.id))
    toastOk(t('orders.delivered'))
    deliverDlg.value = false
  } catch (e) {
    toastError(e)
  } finally {
    deliver.busy = false
  }
}

// ---- close order (§3) ----
const closeDlg = ref(false)
function onClosed(o: Order) {
  applyUpdate(o)
}

// ---- sibling orders of the same checkout (§2/§3) ----
const siblings = ref<SiblingOrder[]>([])
async function loadSiblings(o: AdminOrderDetail) {
  siblings.value = []
  if (!o.checkout_no) return
  if (o.checkout_orders?.length) {
    siblings.value = o.checkout_orders.filter((x) => x.id !== o.id)
    return
  }
  try {
    // best effort: the admin search may match the checkout number
    const r = await api.orders.list({ q: o.checkout_no, page: 1, page_size: 25 })
    siblings.value = (r.items as Array<SiblingOrder & { checkout_no?: string | null }>).filter((x) => x.checkout_no === o.checkout_no && x.id !== o.id)
  } catch {
    siblings.value = []
  }
}
async function copyInput() {
  const v = order.value?.buyer_input
  if (v) toastCopy(await copyText(v))
}

// ---- v8: requeue a held auto-card order / refund before delivery (admin only) ----
const auth = useAuthStore()
const canRequeue = computed(() => auth.isAdmin && order.value?.status === 'manual_review' && order.value.delivery_mode === 'auto_card')
const canRefund = computed(() => auth.isAdmin && (order.value?.status === 'paid' || order.value?.status === 'manual_review') && order.value.kind !== 'reseller_signup')
const requeueBusy = ref(false)
async function requeue() {
  const o = order.value
  if (!o || requeueBusy.value) return
  if (!(await confirmBox(t('orders.requeueConfirm'), t('orders.requeue')))) return
  requeueBusy.value = true
  try {
    applyUpdate(await apiV4.orders.requeueDelivery(o.id))
    toastOk(t('orders.requeued'))
  } catch (e) {
    toastError(e)
  } finally {
    requeueBusy.value = false
  }
}
// ---- #72 B2 / ADR-058: release a held order (accept the payment, hand a failed SMS order over, or close when nothing was paid) ----
const HOLD_REASONS = [
  'requery_mismatch', 'late_payment', 'second_payment', 'out_of_stock', 'bad_amount', 'bad_status', 'missing_trade_no', 'member_paid_directly',
  'amount_changed', 'amount_mismatch', 'procurement_failed',
]
const hold = computed(() => (order.value?.status === 'manual_review' ? order.value.hold ?? null : null))
const holdReasonText = computed(() => {
  const r = hold.value?.reason ?? ''
  return t(`orders.hold.reasons.${HOLD_REASONS.includes(r) ? r : 'other'}`)
})
const canReleaseHold = computed(() => auth.isAdmin && !!hold.value && order.value?.kind !== 'reseller_signup')
// the server lists the exits it would take; an older API without `actions` keeps the #72 rule
const holdActions = computed<HoldAction[]>(() => {
  const h = hold.value
  if (!h) return []
  if (h.actions) return h.actions
  if (h.job_id) return []
  return h.has_payment ? ['accept'] : ['close']
})
const holdDescription = computed(() => {
  const h = hold.value
  if (!h) return ''
  if (h.job_id) return t('orders.hold.viaJob')
  if (holdActions.value.includes('deliver')) return t('orders.hold.smsFailed')
  if (h.paid_differs) return t('orders.hold.paidDiffers')
  return t(h.has_payment ? 'orders.hold.withPayment' : 'orders.hold.noPayment')
})
const HOLD_DIALOG = {
  accept: { title: 'orders.hold.acceptTitle', body: 'orders.hold.withPayment', action: 'orders.hold.accept', done: 'orders.hold.acceptDone', type: 'warning' },
  close: { title: 'orders.hold.closeTitle', body: 'orders.hold.noPayment', action: 'orders.hold.close', done: 'orders.hold.closeDone', type: 'danger' },
  deliver: { title: 'orders.hold.deliverTitle', body: 'orders.hold.deliverHint', action: 'orders.hold.deliver', done: 'orders.hold.deliverDone', type: 'success' },
} as const
const holdDlg = reactive({ open: false, outcome: 'accept' as HoldAction, reason: '', code: '', acceptPaid: false, busy: false })
const holdDlgCfg = computed(() => HOLD_DIALOG[holdDlg.outcome])
const holdDlgReady = computed(() => !!holdDlg.reason.trim() && (holdDlg.outcome !== 'deliver' || holdDlg.code.trim().length >= 4))
const router = useRouter()
function openSupplierJob(id: string) {
  void router.push({ name: 'procurement', query: { job: id } })
}
function openHold(outcome: HoldAction) {
  holdDlg.outcome = outcome
  holdDlg.reason = ''
  holdDlg.code = ''
  // the money that arrived is the price before a staff change: restoring it is the usual exit
  holdDlg.acceptPaid = outcome === 'accept' && !!hold.value?.paid_differs
  holdDlg.open = true
}
async function submitHold() {
  const o = order.value
  if (!o || holdDlg.busy || !holdDlgReady.value) return
  holdDlg.busy = true
  const outcome = holdDlg.outcome
  try {
    applyUpdate(
      await apiV4.orders.releaseHold(o.id, {
        outcome,
        reason: holdDlg.reason.trim(),
        ...(outcome === 'deliver' ? { text: holdDlg.code.trim() } : {}),
        ...(outcome === 'accept' && holdDlg.acceptPaid ? { accept_paid_amount: true } : {}),
      }),
    )
    toastOk(t(HOLD_DIALOG[outcome].done))
    holdDlg.open = false
    holdDlg.code = '' // the code is sealed server-side; do not keep it in the page
  } catch (e) {
    toastError(e)
  } finally {
    holdDlg.busy = false
  }
}
const refundDlg = ref(false)
const refund = reactive({ reference: '', note: '', busy: false, error: '' })
function openRefund() {
  refund.reference = ''
  refund.note = ''
  refund.error = ''
  refundDlg.value = true
}
async function submitRefund() {
  const o = order.value
  if (!o || refund.busy) return
  if (!isValidRefundReference(refund.reference)) {
    refund.error = t('afterSales.v.referenceRequired')
    return
  }
  if (!(await confirmBox(t('orders.refundConfirm'), t('orders.refund')))) return
  refund.busy = true
  try {
    applyUpdate(await apiV4.orders.refund(o.id, { reference: refund.reference.trim(), note: refund.note.trim() || undefined }))
    toastOk(t('orders.refunded'))
    refundDlg.value = false
  } catch (e) {
    toastError(e)
  } finally {
    refund.busy = false
  }
}

const canChangePrice = computed(() => order.value?.status === 'pending_payment')
const canClose = computed(() => order.value?.status === 'pending_payment')
const canDeliver = computed(() => order.value?.status === 'paid' && order.value.delivery_mode === 'manual')

defineExpose({ reload: () => props.orderId && load(props.orderId) })
</script>

<template>
  <el-drawer
    :model-value="!!orderId"
    :title="order ? t('orders.detail', { no: order.order_no }) : ''"
    size="min(560px, 100vw)"
    @close="emit('close')"
  >
    <div v-loading="loading" class="drawer">
      <template v-if="order">
        <div class="head">
          <OrderStatusTag :status="order.status" />
          <span class="price big">{{ money(order.amount) }}</span>
        </div>
        <div class="actions">
          <el-button v-if="canChangePrice" type="primary" plain @click="openPrice">{{ t('orders.changePrice') }}</el-button>
          <el-button v-if="canDeliver" type="success" @click="openDeliver">{{ t('orders.deliver') }}</el-button>
          <el-button v-if="canRequeue" type="warning" plain :loading="requeueBusy" @click="requeue">{{ t('orders.requeue') }}</el-button>
          <el-button v-if="canRefund" type="danger" plain @click="openRefund">{{ t('orders.refund') }}</el-button>
          <el-button v-if="canClose" type="danger" plain @click="closeDlg = true">{{ t('orders.close') }}</el-button>
        </div>

        <el-alert
          v-if="hold"
          class="gap"
          type="warning"
          show-icon
          :closable="false"
          :title="t('orders.hold.title', { reason: holdReasonText })"
          :description="holdDescription"
        >
          <el-button v-if="hold.job_id" size="small" type="primary" plain @click="openSupplierJob(hold.job_id)">{{ t('orders.hold.openJob') }}</el-button>
          <template v-else-if="canReleaseHold">
            <el-button v-if="holdActions.includes('accept')" size="small" type="warning" plain @click="openHold('accept')">{{ t('orders.hold.accept') }}</el-button>
            <el-button v-if="holdActions.includes('deliver')" size="small" type="success" plain @click="openHold('deliver')">{{ t('orders.hold.deliver') }}</el-button>
            <el-button v-if="holdActions.includes('close')" size="small" type="danger" plain @click="openHold('close')">{{ t('orders.hold.close') }}</el-button>
          </template>
        </el-alert>
        <el-dialog v-model="holdDlg.open" :title="t(holdDlgCfg.title)" width="min(92vw, 480px)" append-to-body @closed="holdDlg.code = ''">
          <p class="muted small">{{ t(holdDlgCfg.body) }}</p>
          <el-input
            v-if="holdDlg.outcome === 'deliver'"
            v-model="holdDlg.code"
            class="gap"
            maxlength="256"
            autocomplete="off"
            :placeholder="t('orders.hold.codePlaceholder')"
            data-test="hold-code"
          />
          <el-checkbox v-if="holdDlg.outcome === 'accept' && hold?.paid_differs" v-model="holdDlg.acceptPaid" class="gap" data-test="hold-accept-paid">
            {{ t('orders.hold.acceptPaidAmount') }}
          </el-checkbox>
          <el-input v-model="holdDlg.reason" type="textarea" :rows="3" maxlength="200" show-word-limit :placeholder="t('orders.hold.reason')" />
          <template #footer>
            <el-button @click="holdDlg.open = false">{{ t('common.cancel') }}</el-button>
            <el-button :type="holdDlgCfg.type" :disabled="!holdDlgReady" :loading="holdDlg.busy" @click="submitHold">{{ t(holdDlgCfg.action) }}</el-button>
          </template>
        </el-dialog>
        <el-alert
          v-for="u in order.unresolved_attempts ?? []"
          :key="u.id"
          class="gap"
          type="warning"
          show-icon
          :closable="false"
          :title="t('orders.unknownAttempt.title')"
          :description="t('orders.unknownAttempt.body')"
        >
          <el-button size="small" type="warning" plain @click="openResolve(u.id)">{{ t('orders.unknownAttempt.action') }}</el-button>
        </el-alert>
        <el-dialog v-model="resolveDlg" :title="t('orders.unknownAttempt.dialog')" width="min(92vw, 480px)" append-to-body>
          <p class="muted small">{{ t('orders.unknownAttempt.confirm') }}</p>
          <el-input v-model="resolveNote" type="textarea" :rows="3" maxlength="500" show-word-limit :placeholder="t('orders.unknownAttempt.note')" />
          <template #footer>
            <el-button @click="resolveDlg = false">{{ t('common.cancel') }}</el-button>
            <el-button type="warning" :disabled="resolveNote.trim().length < 10" :loading="resolveBusy" @click="submitResolve">{{ t('orders.unknownAttempt.submit') }}</el-button>
          </template>
        </el-dialog>

        <el-descriptions :column="1" border size="small" class="desc">
          <el-descriptions-item :label="t('orders.col.title')">{{ order.title }}</el-descriptions-item>
          <el-descriptions-item v-if="order.variant_name" :label="t('variants.title')">{{ order.variant_name }}</el-descriptions-item>
          <el-descriptions-item v-if="order.subtotal" :label="t('orders.info.subtotal')">{{ money(order.subtotal) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.upgrade" :label="t('orders.info.upgrade', { plan: order.upgrade.from_plan || '—' })">
            −{{ money(order.upgrade.credit) }} <span class="muted small">({{ t('orders.info.listPrice') }} {{ money(order.upgrade.list_price) }})</span>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.fee && order.fee !== '0' && order.fee !== '0.00'" :label="t('orders.info.fee', { rate: order.fee_rate ?? '' })">{{ money(order.fee) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.discount_minor" :label="t('v5.orders.discount')">
            −{{ money(yuanMinor(order.discount_minor)) }}<template v-if="order.promo_code"> · <span class="mono">{{ order.promo_code }}</span></template>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.reseller" :label="t('v5.orders.store')">{{ order.reseller.store_name }} <span class="mono muted">({{ order.reseller.slug }})</span></el-descriptions-item>
          <el-descriptions-item v-if="order.reseller_markup_minor" :label="t('v5.orders.markup')">{{ money(yuanMinor(order.reseller_markup_minor)) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.cost_minor != null" :label="t('v5.orders.cost')">{{ money(yuanMinor(order.cost_minor)) }}</el-descriptions-item>
          <el-descriptions-item v-if="netMargin !== null" :label="t('v5.orders.margin')"><b :class="netMargin < 0 ? 'neg' : 'pos'">{{ money(yuanMinor(netMargin)) }}</b></el-descriptions-item>
          <el-descriptions-item v-if="order.kind === 'reseller_signup'" :label="t('v5.orders.kind')"><el-tag size="small" type="warning">{{ t('v5.orders.kindSignup') }}</el-tag></el-descriptions-item>
          <el-descriptions-item v-if="order.delivery_deadline" :label="t('v5.orders.deadline')">
            {{ formatDateTime(order.delivery_deadline, locale) }}<el-tag v-if="order.overdue_manual" size="small" type="danger" class="ml">{{ t('v5.orders.overdue') }}</el-tag>
            <el-tag v-if="order.preorder" size="small" type="warning" class="ml">{{ t('v5.orders.preorder', { min: order.preorder.min_days, max: order.preorder.max_days }) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.subtotal" :label="t('orders.info.total')"><b class="price">{{ money(order.amount) }}</b></el-descriptions-item>
          <el-descriptions-item v-if="order.checkout_no" :label="t('orders.info.checkout')">
            <span class="mono small">{{ order.checkout_no }}</span>
            <div v-for="s in siblings" :key="s.id" class="small"><span class="mono">{{ s.order_no }}</span> · {{ s.title }} · {{ money(s.amount) }} · {{ t(`orderStatus.${s.status}`) }}</div>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.refund_reference" :label="t('orders.info.refundReference')"><span class="pre mono">{{ order.refund_reference }}</span></el-descriptions-item>
          <el-descriptions-item v-if="order.cancel_reason" :label="t('orders.info.cancelReason')"><span class="pre">{{ order.cancel_reason }}</span></el-descriptions-item>
          <el-descriptions-item v-if="order.buyer_input" :label="t('orders.info.buyerInput')">
            <p class="pre mono">{{ order.buyer_input }}</p>
            <el-button size="small" @click="copyInput">{{ t('orders.copy') }}</el-button>
          </el-descriptions-item>
          <el-descriptions-item :label="t('orders.col.buyer')">{{ order.buyer.display_name }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.info.buyerEmail')">{{ visibleEmail(order.buyer.email) || '—' }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.info.qty')">{{ order.qty }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.col.mode')">{{ t(`deliveryMode.${order.delivery_mode}`) }}</el-descriptions-item>
          <el-descriptions-item :label="t('payChannel.column')">
            <el-tag v-if="order.channel" size="small" :type="isCryptoChannel(order.channel) ? 'success' : 'primary'" effect="plain">{{ channelLabel(order.channel) }}</el-tag>
            <el-tag v-else size="small" type="info" effect="plain">{{ t('payChannel.none') }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item :label="t('orders.info.version')">v{{ order.version }}</el-descriptions-item>
          <el-descriptions-item v-if="order.quote_id" :label="t('orders.info.quote')"><span class="mono small">{{ order.quote_id }}</span></el-descriptions-item>
          <el-descriptions-item :label="t('orders.col.created')">{{ formatDateTime(order.created_at, locale) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.expires_at" :label="t('orders.info.expiresAt')">{{ formatDateTime(order.expires_at, locale) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.paid_at" :label="t('orders.info.paidAt')">{{ formatDateTime(order.paid_at, locale) }}</el-descriptions-item>
          <el-descriptions-item v-if="order.delivered_at" :label="t('orders.info.deliveredAt')">
            {{ formatDateTime(order.delivered_at, locale) }}<div class="muted small" aria-live="off">{{ deliveredAgo }}</div>
          </el-descriptions-item>
          <el-descriptions-item v-if="autoConfirm" :label="t('orders.info.autoConfirm')">{{ autoConfirm }}</el-descriptions-item>
          <el-descriptions-item v-if="order.after_sales_until" :label="t('orders.info.afterSalesUntil')">
            {{ formatDateTime(order.after_sales_until, locale) }}
            <span class="muted small"> · {{ formatRelative(order.after_sales_until, locale, now) }}</span>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.after_sales" :label="t('nav.afterSales')">
            <RouterLink :to="{ path: '/after-sales', query: { open: order.after_sales.id } }">{{ t(`afterSales.status.${order.after_sales.status}`) }}</RouterLink>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.manual_delivery" :label="t('orders.info.manualDelivery')">
            <p class="pre">{{ order.manual_delivery.text }}</p>
            <div class="copy-row">
              <el-button size="small" @click="copyDelivery">{{ t('orders.copyText') }}</el-button>
              <el-button size="small" @click="copyBuyerMessage">{{ t('orders.copyBuyer') }}</el-button>
            </div>
            <el-image
              v-if="order.manual_delivery.attachment?.kind === 'image'"
              :src="safeAssetUrl(order.manual_delivery.attachment.url) ?? undefined"
              :preview-src-list="[safeAssetUrl(order.manual_delivery.attachment.url) ?? '']"
              fit="cover"
              class="att"
              preview-teleported
            />
          </el-descriptions-item>
        </el-descriptions>

        <SmsOrderInfo v-if="order.delivery_mode === 'upstream_sms'" :order-id="order.id" :version="order.version" />

        <DirectJobLive v-if="order.delivery_mode === 'upstream_direct'" :order-id="order.id" :version="order.version" />

        <h3 class="h3">{{ t('orders.timeline') }}</h3>
        <el-timeline v-if="order.events.length">
          <el-timeline-item v-for="(ev, i) in order.events" :key="i" :timestamp="formatDateTime(ev.at, locale)" placement="top">
            <div>
              <template v-if="ev.from">{{ t(`orderStatus.${ev.from}`) }} → </template>{{ t(`orderStatus.${ev.to}`) }}
              <span class="muted small"> · {{ t('orders.by', { actor: ev.actor }) }}</span>
            </div>
            <div v-if="ev.reason" class="muted small pre">{{ ev.reason }}</div>
          </el-timeline-item>
        </el-timeline>
        <el-empty v-else :description="t('orders.noEvents')" :image-size="60" />

        <SupportSessionBox v-if="order.delivery_mode === 'upstream_direct'" :order-id="order.id" :version="order.version" />
      </template>
    </div>

    <el-dialog v-model="priceDlg" :title="t('orders.changePrice')" width="min(440px, 94vw)" append-to-body>
      <el-form label-position="top" @submit.prevent="submitPrice">
        <el-form-item :label="`${t('orders.newAmount')} (${order?.currency})`" :error="price.error">
          <el-input v-model="price.amount" inputmode="decimal" />
          <div class="small muted hint">
            <template v-if="floorUnit && floorTotal">{{ t('orders.floor', { floor: money(floorUnit), qty: order?.qty ?? 1, total: money(floorTotal) }) }}</template>
            <template v-else>{{ t('orders.floorUnknown') }}</template>
          </div>
        </el-form-item>
        <el-form-item v-if="hasMarkup">
          <el-checkbox v-model="price.removeMarkup">{{ t('orders.reprice.removeMarkup') }}</el-checkbox>
        </el-form-item>
        <el-descriptions v-if="currentBreakdown" :title="t('orders.reprice.current')" :column="1" size="small" border>
          <el-descriptions-item :label="t('orders.reprice.subtotal')">{{ moneyMinor(currentBreakdown.subtotal) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.discount')">{{ moneyMinor(currentBreakdown.discount) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.markup')">{{ moneyMinor(currentBreakdown.markup) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.fee')">{{ moneyMinor(currentBreakdown.fee) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.total')"><b>{{ moneyMinor(currentBreakdown.total) }}</b></el-descriptions-item>
        </el-descriptions>
        <el-descriptions v-if="preview" class="reprice-preview" :title="t('orders.reprice.result')" :column="1" size="small" border>
          <el-descriptions-item :label="t('orders.reprice.subtotal')">{{ moneyMinor(preview.subtotal) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.discount')">{{ moneyMinor(0) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.markup')">{{ moneyMinor(preview.markup) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.fee')">{{ moneyMinor(preview.fee) }}</el-descriptions-item>
          <el-descriptions-item :label="t('orders.reprice.total')"><b>{{ moneyMinor(preview.total) }}</b></el-descriptions-item>
        </el-descriptions>
        <div class="small muted hint">{{ t('orders.reprice.note') }}</div>
        <el-form-item :label="t('orders.reason')" class="reprice-reason">
          <el-input v-model="price.reason" :placeholder="t('orders.reasonPlaceholder')" maxlength="200" show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="priceDlg = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="price.busy" @click="submitPrice">{{ t('common.confirm') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="deliverDlg" :title="t('orders.deliver')" width="min(520px, 94vw)" append-to-body>
      <el-form label-position="top" @submit.prevent="submitDeliver">
        <el-form-item :label="t('orders.deliverText')" :error="deliver.error">
          <el-input v-model="deliver.text" type="textarea" :rows="6" :placeholder="t('orders.deliverPlaceholder')" maxlength="4000" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('orders.attachment')">
          <el-upload :show-file-list="false" :http-request="uploadAttachment" accept="image/jpeg,image/png,image/webp">
            <el-button :loading="deliver.uploading">{{ t('products.form.upload') }}</el-button>
          </el-upload>
          <div class="hint muted full">{{ t('paste.tip') }}</div>
          <el-image v-if="deliver.attachment" :src="safeAssetUrl(deliver.attachment.url) ?? undefined" fit="cover" class="att" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="deliverDlg = false">{{ t('common.cancel') }}</el-button>
        <el-button type="success" :loading="deliver.busy" @click="submitDeliver">{{ t('orders.deliver') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="refundDlg" :title="t('orders.refund')" width="min(460px, 94vw)" append-to-body>
      <el-alert type="warning" :closable="false" show-icon :title="t('orders.refundHint')" class="gap" />
      <el-form label-position="top" @submit.prevent="submitRefund">
        <el-form-item :label="t('afterSales.refundReference')" :error="refund.error">
          <el-input v-model="refund.reference" maxlength="200" show-word-limit :placeholder="t('afterSales.refundReferenceHint')" />
          <div class="small muted hint">{{ t('afterSales.refundReferenceVisible') }}</div>
        </el-form-item>
        <el-form-item :label="t('afterSales.note')">
          <el-input v-model="refund.note" type="textarea" :rows="2" maxlength="500" show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="refundDlg = false">{{ t('common.cancel') }}</el-button>
        <el-button type="danger" :loading="refund.busy" @click="submitRefund">{{ t('afterSales.refundConfirmBtn') }}</el-button>
      </template>
    </el-dialog>

    <CloseOrderDialog v-model="closeDlg" :order-id="order?.id ?? null" :checkout-no="order?.checkout_no" @closed="onClosed" />
  </el-drawer>
</template>

<style scoped>
.pos {
  color: var(--el-color-success);
}
.neg {
  color: var(--el-color-danger);
}
.ml {
  margin-left: 8px;
}
.drawer {
  min-height: 200px;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.reprice-preview,
.reprice-reason {
  margin-top: 12px;
}
.price.big {
  font-size: 22px;
}
.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 12px 0 16px;
}
.actions:empty {
  display: none;
}
.desc {
  margin-bottom: 16px;
}
.h3 {
  font-size: 14px;
  margin: 16px 0 10px;
}
.small {
  font-size: 12px;
}
.hint {
  margin-top: 4px;
  line-height: 1.4;
}
.copy-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 8px;
}
.gap {
  margin-bottom: 12px;
}
.att {
  width: 96px;
  height: 96px;
  border-radius: 8px;
  margin-top: 8px;
}
</style>
