import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import type { PaymentChannel } from '@24goods/shared'
vi.mock('../src/api', () => ({ api: {} }))
const mem = new Map<string, string>()
vi.stubGlobal('localStorage', {
  getItem: (k: string) => mem.get(k) ?? null,
  setItem: (k: string, v: string) => void mem.set(k, String(v)),
  removeItem: (k: string) => void mem.delete(k),
  clear: () => mem.clear(),
})
const { useSiteStore } = await import('../src/stores/site')

const ch = (id: string, permille: number): PaymentChannel => ({
  id,
  label: id,
  fee_rate: `${permille / 10}%`,
  permille,
  fee_whole: false,
})

describe('ADR-063: the picker offers only the channels the item allows', () => {
  beforeEach(() => {
    mem.clear()
    setActivePinia(createPinia())
  })

  it('unrestricted: every enabled channel, the remembered pick wins', () => {
    const site = useSiteStore()
    site.channels = [ch('zpay_alipay', 30), ch('usdt_bep20', 10), ch('usdt_trc20', 0)]
    site.select('usdt_trc20')
    expect(site.offered?.map((c) => c.id)).toEqual(['zpay_alipay', 'usdt_bep20', 'usdt_trc20'])
    expect(site.restricted).toBe(false)
    expect(site.channel?.id).toBe('usdt_trc20')
  })

  it('restricted: a pick outside the list falls back to the first allowed one (as the server prices)', () => {
    const site = useSiteStore()
    site.channels = [ch('zpay_alipay', 30), ch('usdt_bep20', 10), ch('usdt_trc20', 0)]
    site.select('zpay_alipay')
    site.restrict(['usdt_trc20', 'usdt_bep20'])
    expect(site.offered?.map((c) => c.id)).toEqual(['usdt_bep20', 'usdt_trc20'])
    expect(site.restricted).toBe(true)
    expect(site.channel?.id).toBe('usdt_bep20')
    expect(site.permille).toBe(10)
    // the remembered pick is kept for the next unrestricted item
    site.restrict(null)
    expect(site.channel?.id).toBe('zpay_alipay')
    expect(site.restricted).toBe(false)
  })

  it('no channel in common: nothing is offered and nothing can be picked', () => {
    const site = useSiteStore()
    site.channels = [ch('zpay_alipay', 30), ch('usdt_trc20', 0)]
    site.restrict([])
    expect(site.offered).toEqual([])
    expect(site.restricted).toBe(true)
    expect(site.channel).toBeNull()
    // an allowed channel the shop has switched off is not offered either
    site.restrict(['usdc_base'])
    expect(site.offered).toEqual([])
  })
})
