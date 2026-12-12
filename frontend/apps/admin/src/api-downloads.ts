/**
 * Admin file library (owner 2026-12-11): a stable slug per file, many versions, one current.
 *
 * The point of the indirection is that a product description links to `/api/v1/downloads/<slug>/file`
 * and never has to be edited again when the plugin ZIP is replaced.
 */
import { seg, type ApiClient, type I18nText } from '@24goods/shared'

export type DownloadVisibility = 'public' | 'buyer'
export type DownloadStatus = 'active' | 'disabled'
export const DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024

export interface DownloadVersion {
  id: string
  version: string
  notes: string
  sha256: string
  bytes: number
  mime: string
  filename: string
  current: boolean
  created_at: string
}

export interface AdminDownload {
  id: string
  slug: string
  title_i18n: Partial<I18nText>
  note_i18n: Partial<I18nText>
  visibility: DownloadVisibility
  status: DownloadStatus
  /** the stable buyer link, relative so it works on every shop domain */
  url: string
  /** newest first */
  versions: DownloadVersion[]
  created_at: string
  updated_at: string
}

export interface DownloadInput {
  slug: string
  title_i18n: Partial<I18nText>
  note_i18n: Partial<I18nText>
  visibility: DownloadVisibility
  status: DownloadStatus
}

/** Mirrors the backend `SLUG` regex: 2-48 of a-z, 0-9, dashes, not leading with a dash. */
export const DOWNLOAD_SLUG_RE = /^[a-z0-9][a-z0-9-]{1,47}$/
/** Mirrors the backend `VERSION` regex. */
export const DOWNLOAD_VERSION_RE = /^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$/

export function createDownloadsApi(c: ApiClient) {
  return {
    list: () => c.get<{ items: AdminDownload[] }>('/admin/downloads').then((r) => r.items),
    create: (b: DownloadInput) => c.post<AdminDownload>('/admin/downloads', b),
    update: (id: string, b: Partial<Omit<DownloadInput, 'slug'>>) =>
      c.patch<AdminDownload>(`/admin/downloads/${seg(id)}`, b),
    addVersion: (id: string, b: { file: File; version: string; notes?: string; make_current?: boolean }) => {
      const fd = new FormData()
      fd.append('file', b.file, b.file.name)
      fd.append('version', b.version)
      fd.append('notes', b.notes ?? '')
      fd.append('make_current', String(b.make_current ?? true))
      return c.upload<AdminDownload>(`/admin/downloads/${seg(id)}/versions`, fd)
    },
    promote: (id: string, versionId: string) =>
      c.post<AdminDownload>(`/admin/downloads/${seg(id)}/versions/${seg(versionId)}/current`),
    removeVersion: (id: string, versionId: string) =>
      c.delete<AdminDownload>(`/admin/downloads/${seg(id)}/versions/${seg(versionId)}`),
    remove: (id: string) => c.delete<void>(`/admin/downloads/${seg(id)}`),
  }
}
export type DownloadsApi = ReturnType<typeof createDownloadsApi>
