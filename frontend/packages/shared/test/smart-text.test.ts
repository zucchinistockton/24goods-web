import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

describe('smart text in chat (owner 2026-12-11: no icons, tap for actions)', () => {
  const vue = src('chat/components/SmartText.vue')
  const css = src('chat/components/chat.css')

  it('shows a detected email / order no. / number as plain text, without an icon', () => {
    expect(vue).not.toMatch(/✉|🧾/)
    expect(vue).toMatch(/class="gc-detect"[^>]*@click="open\(seg\)"\s*>\{\{ seg\.text \}\}<\/button/)
  })

  it('offers Call only for phone-like numbers and Send email only for emails', () => {
    expect(vue).toMatch(/seg\.kind === 'number' && isPhoneLike\(seg\.text\)\) out\.push\(\{ key: 'call'[^}]*href: `tel:\$\{digits\(seg\)\}`/)
    expect(vue).toMatch(/seg\.kind === 'email'\) out\.push\(\{ key: 'mail'[^}]*href: `mailto:\$\{seg\.text\}`/)
    // tel: carries digits only (and "+"): no other characters from the message reach the link
    expect(vue).toMatch(/function digits\(seg: Segment\): string \{\s*return seg\.text\.replace\(\/\[\\s-\]\/g, ''\)/)
  })

  it('keeps links behind the confirm dialog and Search behind the app adapter', () => {
    expect(vue).toMatch(/if \(await adapter\.confirmOpenUrl\(seg\.href\)\) openExternal\(seg\.href\)/)
    expect(vue).toMatch(/if \(adapter\.search\)/)
  })

  it('has touch-sized actions, a cancel button and closes on Escape', () => {
    expect(css).toMatch(/\.gc-sheet-btn \{[^}]*min-height: 44px/)
    expect(vue).toMatch(/gc-sheet-cancel/)
    expect(vue).toMatch(/e\.key === 'Escape'/)
    expect(vue).toMatch(/role="dialog" aria-modal="true"/)
  })
})
