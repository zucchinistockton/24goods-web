// @ts-nocheck -- node-only test helper (no @types/node in this tsconfig)
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import en from '../src/i18n/en'
import zh from '../src/i18n/zh-CN'

const src = (p: string) => readFileSync(join(__dirname, '..', p), 'utf8')

describe('inbox buyer-risk panel (issue #133 §6, ADR-065)', () => {
  const panel = src('src/components/BuyerRiskPanel.vue')

  it('offers "Block" only to admins and only for a full address', () => {
    expect(panel).toMatch(/v-else-if="auth\.isAdmin && a\.ip"[^>]*@click="openBlock\(a\.ip\)"/)
    // other staff only ever see the masked address
    expect(panel).toMatch(/a\.ip \?\? a\.masked/)
  })

  it('never does float maths on money', () => {
    expect(panel).not.toMatch(/\/ 100|toFixed/)
    expect(panel).toMatch(/fromMinor\(BigInt\(/)
  })

  it('is shown with the buyer in the inbox side panel', () => {
    expect(src('src/components/InboxSidePanel.vue')).toMatch(/<BuyerRiskPanel :user-id="conversation\.buyer\.id" \/>/)
  })

  it('has every string in both languages with the same placeholders', () => {
    const ph = (x: string) => [...x.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
    expect(Object.keys(zh.risk).sort()).toEqual(Object.keys(en.risk).sort())
    for (const k of Object.keys(en.risk)) expect(ph(zh.risk[k]), k).toEqual(ph(en.risk[k]))
  })
})
