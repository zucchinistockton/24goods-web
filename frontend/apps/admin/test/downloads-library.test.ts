import { describe, expect, it } from 'vitest'
import {
  DOWNLOAD_MAX_BYTES,
  DOWNLOAD_SLUG_RE,
  DOWNLOAD_VERSION_RE,
} from '../src/api-downloads'

/**
 * These three constants are copies of server rules (`app/modules/downloads/service.py`,
 * `MAX_DOWNLOAD_BYTES` in `app/modules/uploads/processing.py`). The point of checking them here
 * is that the admin form rejects what the API would reject, instead of showing a 422 after a
 * 20 MB upload.
 */
describe('file library rules (mirror the server)', () => {
  it('accepts the slugs the server accepts', () => {
    for (const ok of ['google-cookie-extension', 'ab', 'a1', 'x'.repeat(48)]) {
      expect(DOWNLOAD_SLUG_RE.test(ok), ok).toBe(true)
    }
    for (const bad of ['', 'a', 'A-b', '-lead', 'with space', 'under_score', 'a/b', 'x'.repeat(49)]) {
      expect(DOWNLOAD_SLUG_RE.test(bad), bad).toBe(false)
    }
  })
  it('accepts the version labels the server accepts', () => {
    for (const ok of ['1', '1.5.0', '2026-12-11', 'v1.0+build.3', '1_0', 'a'.repeat(32)]) {
      expect(DOWNLOAD_VERSION_RE.test(ok), ok).toBe(true)
    }
    for (const bad of ['', ' ', '1.0 beta', '../1.0', '.1', '_1', 'a'.repeat(33)]) {
      expect(DOWNLOAD_VERSION_RE.test(bad), bad).toBe(false)
    }
  })
  it('caps an upload at the server limit', () => {
    expect(DOWNLOAD_MAX_BYTES).toBe(20 * 1024 * 1024)
  })
})
