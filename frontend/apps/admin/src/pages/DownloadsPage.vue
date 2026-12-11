<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus, Upload } from '@element-plus/icons-vue'
import { copyText, formatBytes, formatDateTime } from '@24goods/shared'
import type { UploadFile } from 'element-plus'
import { client } from '../api'
import {
  createDownloadsApi,
  DOWNLOAD_MAX_BYTES,
  DOWNLOAD_SLUG_RE,
  DOWNLOAD_VERSION_RE,
  type AdminDownload,
  type DownloadStatus,
  type DownloadVersion,
  type DownloadVisibility,
} from '../api-downloads'
import { confirmBox, toastError, toastOk } from '../ui'

const { t, locale } = useI18n()
const api = createDownloadsApi(client)
const rows = ref<AdminDownload[]>([])
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    rows.value = await api.list()
  } catch (e) {
    toastError(e)
  } finally {
    loading.value = false
  }
}
onMounted(() => void load())

function replace(d: AdminDownload) {
  const i = rows.value.findIndex((r) => r.id === d.id)
  if (i >= 0) rows.value[i] = d
  else rows.value.push(d)
}
const titleOf = (d: AdminDownload) =>
  (locale.value === 'zh-CN' && d.title_i18n['zh-CN']) || d.title_i18n.en || d.slug
const currentOf = (d: AdminDownload): DownloadVersion | undefined => d.versions.find((v) => v.current)

// ---- the stable link (the whole point: paste it once into a product description) ----
async function copyLink(d: AdminDownload) {
  if (await copyText(d.url)) toastOk(t('downloads.linkCopied'))
}
async function copyMarkdown(d: AdminDownload) {
  if (await copyText(`[${titleOf(d)}](${d.url})`)) toastOk(t('downloads.linkCopied'))
}

// ---- create / edit ----
const dlg = ref(false)
const editing = ref<AdminDownload | null>(null)
const saving = ref(false)
const errors = ref<Record<string, string>>({})
const form = reactive({
  slug: '',
  title_en: '',
  title_zh: '',
  note_en: '',
  note_zh: '',
  visibility: 'buyer' as DownloadVisibility,
  status: 'active' as DownloadStatus,
})

function openEditor(d: AdminDownload | null) {
  editing.value = d
  errors.value = {}
  form.slug = d?.slug ?? ''
  form.title_en = d?.title_i18n.en ?? ''
  form.title_zh = d?.title_i18n['zh-CN'] ?? ''
  form.note_en = d?.note_i18n.en ?? ''
  form.note_zh = d?.note_i18n['zh-CN'] ?? ''
  form.visibility = d?.visibility ?? 'buyer'
  form.status = d?.status ?? 'active'
  dlg.value = true
}
async function save() {
  if (saving.value) return
  const e: Record<string, string> = {}
  if (!editing.value && !DOWNLOAD_SLUG_RE.test(form.slug.trim().toLowerCase())) e.slug = t('downloads.v.slug')
  if (!form.title_en.trim()) e.title = t('downloads.v.title')
  errors.value = e
  if (Object.keys(e).length) return
  saving.value = true
  const body = {
    title_i18n: { en: form.title_en.trim(), 'zh-CN': form.title_zh.trim() },
    note_i18n: { en: form.note_en.trim(), 'zh-CN': form.note_zh.trim() },
    visibility: form.visibility,
    status: form.status,
  }
  try {
    replace(
      editing.value
        ? await api.update(editing.value.id, body)
        : await api.create({ ...body, slug: form.slug.trim().toLowerCase() }),
    )
    toastOk(t('downloads.saved'))
    dlg.value = false
  } catch (e2) {
    toastError(e2)
  } finally {
    saving.value = false
  }
}

// ---- a new version behind the same link ----
const upDlg = ref(false)
const target = ref<AdminDownload | null>(null)
const uploading = ref(false)
const up = reactive({ version: '', notes: '', make_current: true })
const picked = ref<File | null>(null)
const upError = ref('')
const tooBig = computed(() => !!picked.value && picked.value.size > DOWNLOAD_MAX_BYTES)

function openUpload(d: AdminDownload) {
  target.value = d
  picked.value = null
  upError.value = ''
  up.version = ''
  up.notes = ''
  up.make_current = true
  upDlg.value = true
}
function onPick(file: UploadFile) {
  picked.value = (file.raw as File | undefined) ?? null
}
async function doUpload() {
  const d = target.value
  if (!d || uploading.value) return
  if (!picked.value) {
    upError.value = t('downloads.v.file')
    return
  }
  if (tooBig.value) {
    upError.value = t('downloads.v.tooBig', { max: formatBytes(DOWNLOAD_MAX_BYTES, locale.value) })
    return
  }
  if (!DOWNLOAD_VERSION_RE.test(up.version.trim())) {
    upError.value = t('downloads.v.version')
    return
  }
  upError.value = ''
  uploading.value = true
  try {
    replace(
      await api.addVersion(d.id, {
        file: picked.value,
        version: up.version.trim(),
        notes: up.notes.trim(),
        make_current: up.make_current,
      }),
    )
    toastOk(t('downloads.uploaded'))
    upDlg.value = false
  } catch (e) {
    toastError(e)
  } finally {
    uploading.value = false
  }
}

async function promote(d: AdminDownload, v: DownloadVersion) {
  if (!(await confirmBox(t('downloads.promoteConfirm', { version: v.version })))) return
  try {
    replace(await api.promote(d.id, v.id))
    toastOk(t('downloads.promoted', { version: v.version }))
  } catch (e) {
    toastError(e)
  }
}
async function removeVersion(d: AdminDownload, v: DownloadVersion) {
  if (!(await confirmBox(t('downloads.deleteVersionConfirm', { version: v.version })))) return
  try {
    replace(await api.removeVersion(d.id, v.id))
    toastOk(t('downloads.versionDeleted'))
  } catch (e) {
    toastError(e)
  }
}
async function remove(d: AdminDownload) {
  if (!(await confirmBox(t('downloads.deleteConfirm', { title: titleOf(d) })))) return
  try {
    await api.remove(d.id)
    rows.value = rows.value.filter((r) => r.id !== d.id)
    toastOk(t('downloads.deleted'))
  } catch (e) {
    toastError(e)
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <span class="muted">{{ t('downloads.title') }}</span>
      <el-button type="primary" :icon="Plus" @click="openEditor(null)">{{ t('downloads.new') }}</el-button>
    </div>
    <el-alert type="info" :closable="false" show-icon class="gap" :title="t('downloads.intro')" />
    <div class="panel">
      <el-table v-loading="loading" :data="rows" row-key="id" :empty-text="t('common.empty')">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="versions">
              <el-table :data="(row as AdminDownload).versions" size="small" :empty-text="t('downloads.noVersions')">
                <el-table-column :label="t('downloads.col.version')" width="160">
                  <template #default="v">
                    <span class="mono">{{ v.row.version }}</span>
                    <el-tag v-if="v.row.current" size="small" type="success" class="tag">{{ t('downloads.current') }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column :label="t('downloads.col.file')" min-width="200">
                  <template #default="v">
                    <div class="mono small">{{ v.row.filename }}</div>
                    <div class="muted small">{{ v.row.mime }} · {{ formatBytes(v.row.bytes, locale) }}</div>
                  </template>
                </el-table-column>
                <el-table-column :label="t('downloads.col.sha')" min-width="140">
                  <template #default="v"><span class="mono small">{{ v.row.sha256.slice(0, 16) }}…</span></template>
                </el-table-column>
                <el-table-column :label="t('downloads.col.notes')" min-width="160">
                  <template #default="v"><span class="small">{{ v.row.notes }}</span></template>
                </el-table-column>
                <el-table-column :label="t('downloads.col.uploaded')" width="160">
                  <template #default="v">{{ formatDateTime(v.row.created_at, locale) }}</template>
                </el-table-column>
                <el-table-column :label="t('common.actions')" width="170" fixed="right">
                  <template #default="v">
                    <el-button v-if="!v.row.current" link type="primary" @click="promote(row as AdminDownload, v.row as DownloadVersion)">
                      {{ t('downloads.makeCurrent') }}
                    </el-button>
                    <el-button v-if="!v.row.current" link type="danger" @click="removeVersion(row as AdminDownload, v.row as DownloadVersion)">
                      {{ t('common.delete') }}
                    </el-button>
                    <span v-else class="muted small">{{ t('downloads.currentHint') }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('downloads.col.name')" min-width="240">
          <template #default="{ row }">
            <div class="title">{{ titleOf(row as AdminDownload) }}</div>
            <div class="muted small mono">{{ row.url }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('downloads.col.current')" min-width="180">
          <template #default="{ row }">
            <template v-if="currentOf(row as AdminDownload)">
              <span class="mono">{{ currentOf(row as AdminDownload)!.version }}</span>
              <div class="muted small">{{ formatBytes(currentOf(row as AdminDownload)!.bytes, locale) }} · {{ row.versions.length }} {{ t('downloads.versions') }}</div>
            </template>
            <el-tag v-else size="small" type="warning">{{ t('downloads.noVersion') }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('downloads.col.visibility')" width="130">
          <template #default="{ row }">{{ t(`downloads.visibility.${row.visibility}`) }}</template>
        </el-table-column>
        <el-table-column :label="t('common.status')" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">{{ t(`downloads.status.${row.status}`) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('downloads.col.updated')" width="160">
          <template #default="{ row }">{{ formatDateTime(row.updated_at, locale) }}</template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="300" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" :icon="Upload" @click="openUpload(row as AdminDownload)">{{ t('downloads.newVersion') }}</el-button>
            <el-button link type="primary" @click="copyLink(row as AdminDownload)">{{ t('downloads.copyLink') }}</el-button>
            <el-button link type="primary" @click="copyMarkdown(row as AdminDownload)">{{ t('downloads.copyMd') }}</el-button>
            <el-button link type="primary" @click="openEditor(row as AdminDownload)">{{ t('common.edit') }}</el-button>
            <el-button link type="danger" @click="remove(row as AdminDownload)">{{ t('common.delete') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dlg" :title="editing ? t('downloads.edit') : t('downloads.new')" width="min(620px, 96vw)" destroy-on-close>
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item :label="t('downloads.slug')" :error="errors.slug" :required="!editing">
          <el-input v-model="form.slug" class="mono" maxlength="48" :disabled="!!editing" />
          <div class="muted small">{{ editing ? t('downloads.slugFixed') : t('downloads.slugHint') }}</div>
        </el-form-item>
        <el-form-item :label="t('downloads.titleEn')" :error="errors.title" required>
          <el-input v-model="form.title_en" maxlength="80" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('downloads.titleZh')">
          <el-input v-model="form.title_zh" maxlength="80" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('downloads.noteEn')">
          <el-input v-model="form.note_en" type="textarea" :rows="2" maxlength="300" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('downloads.noteZh')">
          <el-input v-model="form.note_zh" type="textarea" :rows="2" maxlength="300" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('downloads.col.visibility')">
          <el-radio-group v-model="form.visibility">
            <el-radio-button value="buyer">{{ t('downloads.visibility.buyer') }}</el-radio-button>
            <el-radio-button value="public">{{ t('downloads.visibility.public') }}</el-radio-button>
          </el-radio-group>
          <div class="muted small">{{ t('downloads.visibilityHint') }}</div>
        </el-form-item>
        <el-form-item :label="t('common.status')">
          <el-radio-group v-model="form.status">
            <el-radio-button value="active">{{ t('downloads.status.active') }}</el-radio-button>
            <el-radio-button value="disabled">{{ t('downloads.status.disabled') }}</el-radio-button>
          </el-radio-group>
          <div class="muted small">{{ t('downloads.statusHint') }}</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">{{ t('common.close') }}</el-button>
        <el-button type="primary" :loading="saving" @click="save">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="upDlg" :title="t('downloads.newVersion')" width="min(560px, 96vw)" destroy-on-close>
      <el-form label-position="top" @submit.prevent="doUpload">
        <el-form-item :label="t('downloads.file')">
          <el-upload :auto-upload="false" :show-file-list="false" :limit="1" accept=".zip,.crx,.pdf,.txt" :on-change="onPick">
            <el-button>{{ t('downloads.choose') }}</el-button>
          </el-upload>
          <div v-if="picked" class="mono small">{{ picked.name }} · {{ formatBytes(picked.size, locale) }}</div>
          <div class="muted small">{{ t('downloads.fileHint', { max: formatBytes(DOWNLOAD_MAX_BYTES, locale) }) }}</div>
        </el-form-item>
        <el-form-item :label="t('downloads.col.version')" required>
          <el-input v-model="up.version" class="mono" maxlength="32" placeholder="1.5.0" />
        </el-form-item>
        <el-form-item :label="t('downloads.col.notes')">
          <el-input v-model="up.notes" type="textarea" :rows="2" maxlength="300" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('downloads.makeCurrentLabel')">
          <el-switch v-model="up.make_current" />
          <div class="muted small">{{ t('downloads.makeCurrentHint') }}</div>
        </el-form-item>
        <el-alert v-if="upError" type="error" :closable="false" :title="upError" />
      </el-form>
      <template #footer>
        <el-button @click="upDlg = false">{{ t('common.close') }}</el-button>
        <el-button type="primary" :loading="uploading" @click="doUpload">{{ t('downloads.upload') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.title {
  font-weight: 500;
}
.small {
  font-size: 12px;
}
.gap {
  margin-bottom: 12px;
}
.versions {
  padding: 8px 16px 12px;
}
.tag {
  margin-left: 6px;
}
</style>
