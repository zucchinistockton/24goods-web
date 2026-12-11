import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { buyerPriceFit, feeBreakdown, fromMinor } from '../src'

interface Case {
  target: number
  permille: number
  whole: boolean
  subtotal: number | null
  fee?: number
  total?: number
  exact?: boolean
  above_subtotal?: number
  above_total?: number
}
// the same vectors are checked against the server's split_amount (backend/tests/test_buyer_price_vectors.py)
const { cases } = JSON.parse(readFileSync(new URL('./fixtures/buyer-price.json', import.meta.url), 'utf8')) as { cases: Case[] }

describe('buyer-price calculator (ADR-062)', () => {
  it.each(cases)('target $target at $permille‰ whole=$whole', (c) => {
    const fit = buyerPriceFit(BigInt(c.target), c.permille, c.whole)
    if (c.subtotal === null) {
      expect(fit).toBeNull()
      return
    }
    expect(fit).not.toBeNull()
    expect(fit!.subtotal).toBe(BigInt(c.subtotal))
    expect(fit!.fee).toBe(BigInt(c.fee!))
    expect(fit!.total).toBe(BigInt(c.total!))
    expect(fit!.exact).toBe(c.exact)
    expect(fit!.above.subtotal).toBe(BigInt(c.above_subtotal!))
    expect(fit!.above.total).toBe(BigInt(c.above_total!))
  })

  it('agrees with the storefront fee lines for the price it proposes', () => {
    for (const c of cases) {
      const fit = buyerPriceFit(BigInt(c.target), c.permille, c.whole)
      if (!fit) continue
      const shown = feeBreakdown(fromMinor(fit.subtotal), 0, c.permille, c.whole)
      expect(shown.total).toBe(fromMinor(fit.total))
    }
  })

  it('is never above the target and never leaves a larger fitting price', () => {
    for (const whole of [false, true]) {
      for (const pm of [0, 1, 25, 30, 50, 60, 200]) {
        for (let t = 1n; t < 3000n; t += 7n) {
          const fit = buyerPriceFit(t, pm, whole)
          if (!fit) continue
          expect(fit.total <= t).toBe(true)
          expect(fit.above.total > t).toBe(true)
        }
      }
    }
  })

  it('refuses nonsense input', () => {
    expect(buyerPriceFit(0n, 50)).toBeNull()
    expect(buyerPriceFit(-5n, 50)).toBeNull()
    expect(buyerPriceFit(1000n, Number.NaN)).toEqual(buyerPriceFit(1000n, 0)) // treated as no fee
  })
})
