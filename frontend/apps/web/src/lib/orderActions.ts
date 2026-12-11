/** Pay / cancel flows shared by My Orders and the order detail page (review-v4 §2, §3). */
import { errorExtra, isApiError, safePayUrl, type ChannelTotals, type Order } from '@24goods/shared'
import { api } from '../api'
import { useSiteStore } from '../stores/site'
import { i18n } from '../i18n'
import { closeToast, confirm, showLoadingToast, showSuccessToast, showToast, toastError } from '../ui'

const t = (k: string, p?: Record<string, unknown>) => i18n.global.t(k, p ?? {})

/** ADR-063: the channels the server priced for an order / checkout; only these can pay it. */
export function allowedOf(ct: ChannelTotals | null | undefined): string[] | null {
  return ct ? Object.keys(ct) : null
}

/**
 * Channel to pay with: the buyer's pick when the item allows it, else Alipay / the first allowed
 * channel (Alipay when channels are not loaded). `allowed` = `allowedOf(view.channel_totals)`.
 */
async function channelId(allowed?: string[] | null): Promise<string | undefined> {
  const site = useSiteStore()
  await site.loadChannels()
  return site.pickFor(allowed ?? null)?.id
}

function go(payUrl: string): void {
  const safe = safePayUrl(payUrl)
  if (!safe) throw new Error('unsafe pay_url')
  showLoadingToast({ message: t('order.paying'), forbidClick: true, duration: 0 })
  window.location.assign(safe)
}

export { channelId }

/**
 * Pays a combined checkout. Without `allowed` the checkout is read first: its members may allow
 * fewer channels than any one order. `channel` (USDT retry) pins the channel.
 */
export async function payCheckout(no: string, allowed?: string[] | null, channel?: string): Promise<void> {
  try {
    const ids = channel || allowed !== undefined ? allowed : allowedOf((await api.checkout.get(no)).channel_totals)
    go((await api.checkout.pay(no, channel ?? (await channelId(ids)))).pay_url)
  } catch (e) {
    closeToast()
    toastError(e)
    throw e
  }
}

/** Pays a single order; a member of a combined checkout is paid through the checkout (409 pay_via_checkout). */
export async function payOrder(
  o: Pick<Order, 'id' | 'checkout_no'> & { channel_totals?: ChannelTotals | null },
  channel?: string,
): Promise<void> {
  if (o.checkout_no) return payCheckout(o.checkout_no, undefined, channel)
  try {
    go((await api.orders.pay(o.id, channel ?? (await channelId(allowedOf(o.channel_totals))))).pay_url)
  } catch (e) {
    closeToast()
    if (isApiError(e) && e.code === 'pay_via_checkout') {
      const no = errorExtra(e).checkout_no
      if (typeof no === 'string' && no) return payCheckout(no, undefined, channel)
    }
    toastError(e)
    throw e
  }
}

/** Confirm + cancel. Resolves true when the order (or its whole checkout) was cancelled. */
export async function cancelPending(o: Pick<Order, 'id' | 'checkout_no'>, memberCount = 0): Promise<boolean> {
  const message =
    o.checkout_no && memberCount > 1 ? t('cancel.messageCheckout', { n: memberCount }) : t('cancel.message')
  if (!(await confirm(t('cancel.title'), message))) return false
  try {
    if (o.checkout_no) await api.checkout.cancel(o.checkout_no)
    else await api.orders.cancel(o.id)
    showSuccessToast(t('cancel.done'))
    return true
  } catch (e) {
    if (isApiError(e) && e.code === 'already_paid') showToast(t('cancel.alreadyPaid'))
    else toastError(e)
    return false
  }
}
