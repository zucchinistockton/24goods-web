/**
 * TOTP (RFC 6238) for a delivered "2FA secret" field, computed in the buyer's OWN browser.
 *
 * Owner request 2026-12-11: buyers who get `email----password----<base32 secret>` do not know what
 * the third part is, and paste the whole line (or the separator) into the site's authenticator box.
 * So we name the field and show the six digits ourselves.
 *
 * Why not a link to a public 2FA page: that secret is a live second factor of the account we just
 * sold. Here it never leaves the device, there is no request to make and it works offline. Web
 * Crypto only (HMAC-SHA1, what every authenticator app uses), no dependency.
 */
const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
export const TOTP_STEP_S = 30
/** A label the owner gave the field ("2FA secret", "2FA 密钥", "动态口令"), in either language. */
const TWOFA_LABEL = /2\s?fa|two[\s-]?factor|totp|authenticator|两步|二步|验证器|动态口令|动态密码|令牌/i

/** Drop the spaces and dashes authenticator exports add, and the base32 padding. */
export function normalizeSecret(raw: string): string {
  return raw.replace(/[\s-]/g, '').replace(/=+$/, '').toUpperCase()
}

export function isTotpSecret(raw: string): boolean {
  const s = normalizeSecret(raw)
  return s.length >= 16 && s.length <= 128 && /^[A-Z2-7]+$/.test(s)
}

/**
 * Is this delivered field an authenticator secret? The owner's label decides; without a telling
 * label, a long base32 value in a MULTI-field card (an account: login, password, secret) does.
 * A single-field card is a redemption code and never offers 2FA, whatever it looks like.
 */
export function isTwoFactorField(label: string, value: string, fieldCount: number): boolean {
  if (!isTotpSecret(value)) return false
  if (TWOFA_LABEL.test(label)) return true
  return fieldCount > 1 && normalizeSecret(value).length >= 26
}

export function base32Bytes(raw: string): Uint8Array {
  const s = normalizeSecret(raw)
  const out = new Uint8Array(Math.floor((s.length * 5) / 8))
  let bits = 0
  let value = 0
  let i = 0
  for (const ch of s) {
    const idx = B32.indexOf(ch)
    if (idx < 0) throw new Error('not base32')
    value = (value << 5) | idx
    bits += 5
    if (bits >= 8) {
      bits -= 8
      out[i++] = (value >>> bits) & 0xff
    }
  }
  return out.slice(0, i) // a copy with its OWN buffer: Web Crypto's BufferSource is strict
}

/** Web Crypto is unavailable over plain HTTP (and in very old browsers): the UI then hides this. */
export function totpAvailable(): boolean {
  return typeof globalThis.crypto?.subtle?.importKey === 'function'
}

/** Seconds until the current code changes. */
export function totpSecondsLeft(atMs: number = Date.now(), stepS: number = TOTP_STEP_S): number {
  return stepS - (Math.floor(atMs / 1000) % stepS)
}

/** The step the moment belongs to: the caller recomputes the code when it changes. */
export function totpStep(atMs: number = Date.now(), stepS: number = TOTP_STEP_S): number {
  return Math.floor(atMs / 1000 / stepS)
}

/**
 * The digits of a code someone TYPED or PASTED into a one-time-code box (owner 2026-12-11: people
 * paste the whole credential line, the separator, or "Your code is 123456").
 *
 * * only digits typed: taken as they come (an incomplete code must stay incomplete);
 * * anything else: the run of exactly ``digits`` digits in it, else the last longer run;
 * * no such run (someone pasted the 2FA SECRET, not a code): ``''`` — the box stays empty rather
 *   than spending one of the account's few tries on a guess.
 */
export function pickOtp(raw: string, digits = 6): string {
  const s = raw.replace(/[\s-]/g, '')
  if (/^\d*$/.test(s)) return s.slice(0, digits)
  const runs = s.match(new RegExp(`\\d{${digits},}`, 'g')) ?? []
  return (runs.find((r) => r.length === digits) ?? runs[runs.length - 1] ?? '').slice(0, digits)
}

export async function totpCode(
  secret: string,
  atMs: number = Date.now(),
  digits = 6,
  stepS: number = TOTP_STEP_S,
): Promise<string> {
  const counter = totpStep(atMs, stepS)
  const msg = new DataView(new ArrayBuffer(8))
  msg.setUint32(0, Math.floor(counter / 2 ** 32)) // 64-bit big-endian counter, in two halves
  msg.setUint32(4, counter >>> 0)
  const bytes = new Uint8Array(base32Bytes(secret))
  const key = await crypto.subtle.importKey('raw', bytes, { name: 'HMAC', hash: 'SHA-1' }, false, ['sign'])
  const mac = new Uint8Array(await crypto.subtle.sign('HMAC', key, msg.buffer))
  const off = mac[mac.length - 1] & 0x0f // RFC 4226 dynamic truncation
  const bin = ((mac[off] & 0x7f) << 24) | (mac[off + 1] << 16) | (mac[off + 2] << 8) | mac[off + 3]
  return String(bin % 10 ** digits).padStart(digits, '0')
}
