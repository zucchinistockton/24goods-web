// @ts-nocheck -- node-only test helper (no @types/node in this tsconfig)
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import en from '../src/i18n/en'
import zh from '../src/i18n/zh-CN'

const src = (p: string) => readFileSync(join(__dirname, '..', p), 'utf8')

describe('anti-scam notice with every payment QR (issue #133 §5)', () => {
  for (const page of ['src/pages/EpayPayPage.vue', 'src/pages/UsdtPayPage.vue']) {
    it(`${page}: the notice sits directly above the QR, in the same card`, () => {
      const s = src(page)
      const notice = s.indexOf('<ScamNotice')
      const qr = s.indexOf(':alt="t(\'pay.qrAlt\')"')
      expect(notice).toBeGreaterThan(0)
      expect(qr).toBeGreaterThan(notice)
      // nothing but the notice's own props between the notice and the QR image
      expect(s.slice(notice, qr)).not.toMatch(/<\/template>|<template/)
      // the order number and amount are passed, so a forwarded screenshot names the order
      expect(s.slice(notice, qr)).toMatch(/:order-no=/)
      expect(s.slice(notice, qr)).toMatch(/:amount=/)
    })
  }

  it('is never drawn into the QR image (scanning must stay reliable)', () => {
    const c = src('src/components/ScamNotice.vue')
    expect(c).not.toMatch(/qr_svg|<svg|canvas/i)
  })

  it('has the same placeholders in both languages', () => {
    const keys = ['title', 'order', 'body'] as const
    const ph = (x: string) => [...x.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
    for (const k of keys) {
      expect(en.pay.scam[k]).toBeTruthy()
      expect(zh.pay.scam[k]).toBeTruthy()
      expect(ph(zh.pay.scam[k])).toEqual(ph(en.pay.scam[k]))
    }
    expect(ph(en.pay.scam.body)).toEqual(['store'])
  })
})
