import { onScopeDispose, ref, watch, type Ref } from 'vue'
import type { Router } from 'vue-router'

/** Seconds between "payment received" and opening the order (owner 2026-12-11). */
export const PAID_REDIRECT_S = 3

/** Where a finished payment leads: the order itself, or the order list for a cart checkout (`C…`). */
export function paidTarget(no: string): string {
  return no.toUpperCase().startsWith('C') ? '/orders' : `/orders/${encodeURIComponent(no)}`
}

/**
 * Once the pay page sees the payment, count down and open the order, where the buyer finds the
 * card codes and delivery. The buyer can open it at once or stay. The countdown pauses while the
 * tab is in the background. Display only: the server's notify pipeline alone fulfils.
 */
export function usePaidRedirect(paid: Ref<boolean>, no: Ref<string>, router: Router) {
  const left = ref<number | null>(null)
  let timer: ReturnType<typeof setInterval> | null = null
  let done = false

  function stop() {
    if (timer) clearInterval(timer)
    timer = null
  }
  function stay() {
    stop()
    done = true
    left.value = null
  }
  function go() {
    stay()
    void router.replace(paidTarget(no.value))
  }
  watch(
    paid,
    (p) => {
      if (!p || done || timer) return
      left.value = PAID_REDIRECT_S
      timer = setInterval(() => {
        if (typeof document !== 'undefined' && document.hidden) return
        if (left.value !== null && left.value > 1) left.value -= 1
        else go()
      }, 1000)
    },
    { immediate: true },
  )
  onScopeDispose(stop)
  return { left, stay, go }
}
