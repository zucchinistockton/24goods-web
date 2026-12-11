import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import type { PaymentChannel, SiteFeatures, SiteInfo } from '@24goods/shared'
import { BRAND, DEFAULT_PAY_CHANNEL, isWhiteLabel, promoAvailable } from '@24goods/shared'
import { currentLocale } from '../i18n'
import { api } from '../api'

const PICK_KEY = 'pay_channel'
function readPick(): string | null {
  try {
    return localStorage.getItem(PICK_KEY)
  } catch {
    return null
  }
}

export const useSiteStore = defineStore('site', () => {
  const site = ref<SiteInfo | null>(null)
  const channels = ref<PaymentChannel[] | null>(null)
  let loading: Promise<void> | null = null
  let loadingChannels: Promise<void> | null = null
  function load(): Promise<void> {
    if (site.value) return Promise.resolve()
    loading ??= api
      .site()
      .then((s) => {
        site.value = s
      })
      .catch(() => undefined)
      .finally(() => {
        loading = null
      })
    return loading
  }
  /** GET /site/payment-channels: the fee is shown before an order exists (never trusted). */
  function loadChannels(): Promise<void> {
    if (channels.value) return Promise.resolve()
    loadingChannels ??= api
      .paymentChannels()
      .then((c) => {
        channels.value = c
      })
      .catch(() => undefined)
      .finally(() => {
        loadingChannels = null
      })
    return loadingChannels
  }
  /** The buyer's pick among the ENABLED channels (remembered per browser; a convenience only). */
  const selectedId = ref<string | null>(readPick())
  function select(id: string): void {
    selectedId.value = id
    try {
      localStorage.setItem(PICK_KEY, id)
    } catch {
      /* private mode / blocked storage: the pick just isn't remembered */
    }
  }
  /**
   * ADR-063: the item on screen may be payable with only some channels (product `pay_channels`,
   * or the server's per-order / per-cart `channel_totals` keys). Set by the page showing it,
   * cleared when it leaves; null = every enabled channel. A convenience only: the server refuses
   * any other channel.
   */
  const allowed = ref<string[] | null>(null)
  function restrict(ids: string[] | null | undefined): void {
    allowed.value = ids ? [...ids] : null
  }
  const offered = computed<PaymentChannel[] | null>(() => {
    const ids = allowed.value
    return ids && channels.value ? channels.value.filter((c) => ids.includes(c.id)) : channels.value
  })
  /** Fewer channels than the shop offers can be used for the item on screen. */
  const restricted = computed(
    () => !!offered.value && !!channels.value && offered.value.length < channels.value.length,
  )
  /** The pick if it is in `list`, else Alipay, else the first one (the server prices the same way). */
  function pickIn(list: PaymentChannel[] | null): PaymentChannel | null {
    return (
      list?.find((c) => c.id === selectedId.value) ??
      list?.find((c) => c.id === DEFAULT_PAY_CHANNEL) ??
      list?.[0] ??
      null
    )
  }
  /** Channel used for pay + fee display: the pick if still offered, else Alipay, else the first offered. */
  const channel = computed<PaymentChannel | null>(() => pickIn(offered.value))
  /**
   * Channel to pay an order / checkout with, given the ids the server priced for it (its
   * `channel_totals` keys): independent of the page's own restriction. null ids = the page's offer.
   */
  function pickFor(ids: string[] | null): PaymentChannel | null {
    return pickIn(ids ? (channels.value?.filter((c) => ids.includes(c.id)) ?? null) : offered.value)
  }
  const permille = computed(() => channel.value?.permille ?? 0)
  const feeWhole = computed(() => channel.value?.fee_whole === true)
  /** Feature toggles: everything defaults to on (older backends / not loaded yet), resellers to off. */
  const features = computed<SiteFeatures>(() => ({
    registration: true,
    guest_checkout: true,
    cart: true,
    promo_codes: true,
    resellers: false,
    voice_messages: true,
    lookup: true,
    google_login: false,
    ...(site.value?.features ?? {}),
  }))
  const storefront = computed(() => site.value?.storefront ?? null)
  const showPromo = computed(() => promoAvailable(site.value))
  const googleLogin = computed(() => site.value?.google_login === true && features.value.google_login)
  /** general.site_name_i18n override, else the brand.ts name (zh-CN: 客思维). Storefront name wins in the header. */
  const siteName = computed(() => {
    const loc = currentLocale()
    const o = site.value?.general?.site_name_i18n?.[loc]?.trim()
    if (o) return o
    return loc === 'zh-CN' ? BRAND.nameZh : BRAND.name
  })
  const whiteLabel = computed(() => isWhiteLabel(site.value))
  /** Set by the order page: a storefront order always shows its own store's name. */
  const orderStoreName = ref<string | null>(null)
  /** Name shown wherever the brand would appear: the store name on a white-label storefront. */
  const headerName = computed(
    () => orderStoreName.value ?? (whiteLabel.value ? storefront.value!.store_name : siteName.value),
  )
  const legal = computed(() => (site.value?.legal?.enabled ? site.value.legal : null))
  const manualNoteRaw = computed(() => site.value?.delivery?.manual_note ?? null)
  const manualDefaultHours = computed(() => site.value?.delivery?.manual_eta_hours ?? 24)
  return {
    site,
    channels,
    channel,
    offered,
    restricted,
    restrict,
    pickFor,
    selectedId,
    select,
    permille,
    feeWhole,
    load,
    loadChannels,
    features,
    storefront,
    showPromo,
    googleLogin,
    siteName,
    headerName,
    orderStoreName,
    whiteLabel,
    legal,
    manualNoteRaw,
    manualDefaultHours,
  }
})
