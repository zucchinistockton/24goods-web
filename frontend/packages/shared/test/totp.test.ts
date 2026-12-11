import { describe, expect, it } from 'vitest'
import { base32Bytes, isTotpSecret, isTwoFactorField, normalizeSecret, pickOtp, totpCode, totpSecondsLeft, totpStep } from '../src/totp'

/** RFC 6238 appendix B, SHA-1: the secret is ASCII "12345678901234567890". */
const RFC = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'

describe('normalizeSecret / isTotpSecret', () => {
  it('drops what authenticator exports add', () => {
    expect(normalizeSecret(' kvpw sdvh-fhed pfqb ')).toBe('KVPWSDVHFHEDPFQB')
    expect(normalizeSecret('MZXW6===')).toBe('MZXW6')
  })
  it('accepts a base32 secret and refuses anything else', () => {
    expect(isTotpSecret('KVPWSDVHFHEDPFQBKTRRBJNJSA6Y4LDP')).toBe(true)
    expect(isTotpSecret('kvpw sdvh fhed pfqb')).toBe(true) // 16 after normalising
    expect(isTotpSecret('KVPWSDVH')).toBe(false) // too short
    expect(isTotpSecret('ABCDEFGH01234567')).toBe(false) // 0 and 1 are not base32
    expect(isTotpSecret('user@example.com')).toBe(false)
    expect(isTotpSecret('')).toBe(false)
  })
})

describe('isTwoFactorField', () => {
  it('follows the owner label in either language', () => {
    expect(isTwoFactorField('2FA secret', RFC, 3)).toBe(true)
    expect(isTwoFactorField('2FA 密钥', RFC, 3)).toBe(true)
    expect(isTwoFactorField('动态口令', RFC, 3)).toBe(true)
    expect(isTwoFactorField('Authenticator key', RFC, 3)).toBe(true)
  })
  it('takes a long base32 value in an account card without a label', () => {
    expect(isTwoFactorField('', RFC, 3)).toBe(true)
    expect(isTwoFactorField('Password', 'KVPWSDVHFHEDPFQB', 3)).toBe(false) // 16: too short to guess
  })
  it('never offers a code for a one-field card (a redemption code)', () => {
    expect(isTwoFactorField('', RFC, 1)).toBe(false)
    expect(isTwoFactorField('Code', RFC, 1)).toBe(false)
  })
  it('refuses a value that is not a secret, label or not', () => {
    expect(isTwoFactorField('2FA secret', 'not a secret', 3)).toBe(false)
  })
})

describe('base32Bytes', () => {
  it('decodes the RFC secret', () => {
    expect(new TextDecoder().decode(base32Bytes(RFC))).toBe('12345678901234567890')
  })
  it('refuses a character outside the alphabet', () => {
    expect(() => base32Bytes('KVPW$DVHFHEDPFQB')).toThrow()
  })
})

describe('totpCode', () => {
  // RFC 6238 appendix B (SHA-1), the last 6 digits of each 8-digit vector
  it.each([
    [59, '287082'],
    [1111111109, '081804'],
    [1111111111, '050471'],
    [1234567890, '005924'],
    [2000000000, '279037'],
    [20000000000, '353130'],
  ])('matches the RFC vector at T=%i', async (seconds, code) => {
    expect(await totpCode(RFC, seconds * 1000)).toBe(code)
  })
  it('is the same for every moment of one 30 s step and changes at the next', async () => {
    const a = await totpCode(RFC, 30_000) // the step covering 30.000-59.999 s
    expect(await totpCode(RFC, 59_999)).toBe(a)
    expect(await totpCode(RFC, 60_000)).not.toBe(a)
    expect(totpStep(60_000)).toBe(totpStep(30_000) + 1)
  })
  it('ignores spaces and dashes in the secret', async () => {
    expect(await totpCode('gezd gnbv gy3t qojq-gezd-gnbv-gy3t-qojq', 59_000)).toBe('287082')
  })
})

describe('pickOtp', () => {
  it('keeps digits as they are typed', () => {
    expect(pickOtp('')).toBe('')
    expect(pickOtp('123')).toBe('123')
    expect(pickOtp('123456')).toBe('123456')
    expect(pickOtp('1234567')).toBe('123456')
  })
  it('takes the code out of what people paste', () => {
    expect(pickOtp('123 456')).toBe('123456')
    expect(pickOtp('123-456')).toBe('123456')
    expect(pickOtp('Your code is 123456')).toBe('123456')
    expect(pickOtp('code: 123456 (expires in 30s)')).toBe('123456')
  })
  it('stays empty when the paste holds no code (a secret, a whole delivered line)', () => {
    expect(pickOtp(RFC)).toBe('')
    expect(pickOtp(`a@b.test----x----${RFC}`)).toBe('')
  })
  it('takes the last long run when nothing is exactly six digits', () => {
    expect(pickOtp('acct 11112222 code 98765432')).toBe('987654')
  })
})

describe('totpSecondsLeft', () => {
  it('counts down to the next step', () => {
    expect(totpSecondsLeft(0)).toBe(30)
    expect(totpSecondsLeft(59_000)).toBe(1)
    expect(totpSecondsLeft(60_000)).toBe(30)
  })
})
