// @ts-nocheck -- node-only test helper (no @types/node in this tsconfig)
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { effectScope, nextTick, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PAID_REDIRECT_S, paidTarget, usePaidRedirect } from '../src/lib/paidRedirect'

const src = (p: string) => readFileSync(join(__dirname, '..', p), 'utf8')

describe('open the order after a payment (owner 2026-12-11)', () => {
  afterEach(() => vi.useRealTimers())

  it('leads an order to its own page and a cart checkout to the order list', () => {
    expect(paidTarget('GABCDEFGH2345')).toBe('/orders/GABCDEFGH2345')
    expect(paidTarget('CABCDEFGH2345')).toBe('/orders')
    expect(paidTarget('a/b')).toBe('/orders/a%2Fb')
  })

  it('counts down once paid, then replaces the pay page with the order', async () => {
    vi.useFakeTimers()
    const router = { replace: vi.fn(() => Promise.resolve()) }
    const paid = ref(false)
    const scope = effectScope()
    const r = scope.run(() => usePaidRedirect(paid, ref('GABCDEFGH2345'), router as never))!
    expect(r.left.value).toBeNull()
    paid.value = true
    await nextTick()
    expect(r.left.value).toBe(PAID_REDIRECT_S)
    vi.advanceTimersByTime((PAID_REDIRECT_S - 1) * 1000)
    expect(router.replace).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1000)
    expect(router.replace).toHaveBeenCalledWith('/orders/GABCDEFGH2345')
    scope.stop()
  })

  it('stays when the buyer asks to', async () => {
    vi.useFakeTimers()
    const router = { replace: vi.fn(() => Promise.resolve()) }
    const scope = effectScope()
    const r = scope.run(() => usePaidRedirect(ref(true), ref('GABCDEFGH2345'), router as never))!
    r.stay()
    vi.advanceTimersByTime(10_000)
    expect(router.replace).not.toHaveBeenCalled()
    expect(r.left.value).toBeNull()
    scope.stop()
  })

  it('is used by both pay pages', () => {
    for (const page of ['src/pages/EpayPayPage.vue', 'src/pages/UsdtPayPage.vue']) {
      expect(src(page)).toMatch(/usePaidRedirect\(/)
      expect(src(page)).toMatch(/t\('pay\.openingOrder'/)
    }
  })
})
