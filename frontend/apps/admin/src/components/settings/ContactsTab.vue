<script setup lang="ts">
/**
 * Fallback contact channels (owner 2026-12-11): the other platforms buyers can reach the shop on.
 *
 * Two independent uses — pre-sales (shown in chat) and on failure (sent into the thread and shown
 * on the order when its placement fails). Both off by default; while both are off the public
 * `GET /site` withholds the list entirely.
 */
import { reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiV5 } from '../../api'
import { CONTACT_KINDS, type AdminSiteV5, type ContactItemCfg, type ContactKind } from '../../api-v5'
import { useSave } from '../../composables/useSave'

const MAX = 8
const props = defineProps<{ site: AdminSiteV5 }>()
const emit = defineEmits<{ saved: [s: AdminSiteV5] }>()
const { t } = useI18n()
const { saving, run } = useSave()
const error = ref('')
const f = reactive({ presales: false, onFailure: false, note_en: '', note_zh: '', items: [] as ContactItemCfg[] })

watch(
  () => props.site.contacts,
  (c) => {
    f.presales = c?.presales_enabled ?? false
    f.onFailure = c?.on_failure_enabled ?? false
    f.note_en = c?.note_i18n?.en ?? ''
    f.note_zh = c?.note_i18n?.['zh-CN'] ?? ''
    f.items = (c?.items ?? []).map((i) => ({ ...i }))
  },
  { immediate: true },
)

function add() {
  if (f.items.length < MAX) f.items.push({ kind: 'telegram' as ContactKind, label: '', value: '', url: '' })
}
function remove(i: number) {
  f.items.splice(i, 1)
}
async function save() {
  const items = f.items.map((i) => ({ kind: i.kind, label: i.label.trim(), value: i.value.trim(), url: i.url.trim() }))
  if (items.some((i) => !i.value && !i.url)) {
    error.value = t('v5.contacts.needValue')
    return
  }
  if (items.some((i) => i.url && !i.url.startsWith('https://'))) {
    error.value = t('v5.contacts.badUrl')
    return
  }
  error.value = ''
  const r = await run(() =>
    apiV5.site.put({
      contacts: {
        presales_enabled: f.presales,
        on_failure_enabled: f.onFailure,
        note_i18n: { en: f.note_en.trim(), 'zh-CN': f.note_zh.trim() },
        items,
      },
    }),
  )
  if (r) emit('saved', r)
}
</script>

<template>
  <el-form label-position="top" class="wrap" @submit.prevent="save">
    <section class="panel block">
      <h2 class="h2">{{ t('v5.contacts.title') }}</h2>
      <p class="muted small">{{ t('v5.contacts.note') }}</p>
      <el-form-item :label="t('v5.contacts.presales')">
        <el-switch v-model="f.presales" />
        <div class="muted small full">{{ t('v5.contacts.presalesHint') }}</div>
      </el-form-item>
      <el-form-item :label="t('v5.contacts.onFailure')">
        <el-switch v-model="f.onFailure" />
        <div class="muted small full">{{ t('v5.contacts.onFailureHint') }}</div>
      </el-form-item>
      <el-form-item :label="`${t('v5.contacts.noteLabel')} (${t('lang.en')})`">
        <el-input v-model="f.note_en" maxlength="200" show-word-limit :placeholder="t('v5.contacts.notePlaceholder')" />
      </el-form-item>
      <el-form-item :label="`${t('v5.contacts.noteLabel')} (${t('lang.zh')})`">
        <el-input v-model="f.note_zh" maxlength="200" show-word-limit />
      </el-form-item>
    </section>

    <section class="panel block">
      <h2 class="h2">{{ t('v5.contacts.items') }}</h2>
      <p class="muted small">{{ t('v5.contacts.itemsHint') }}</p>
      <div v-for="(item, i) in f.items" :key="i" class="row">
        <el-select v-model="item.kind" class="kind" :placeholder="t('v5.contacts.kind')">
          <el-option v-for="k in CONTACT_KINDS" :key="k" :value="k" :label="t(`v5.contacts.kinds.${k}`)" />
        </el-select>
        <el-input v-model="item.label" class="label" maxlength="40" :placeholder="t('v5.contacts.label')" />
        <el-input v-model="item.value" class="value" maxlength="120" :placeholder="t('v5.contacts.valuePlaceholder')" />
        <el-input v-model="item.url" class="url" maxlength="300" :placeholder="t('v5.contacts.urlPlaceholder')" />
        <el-button text type="danger" @click="remove(i)">{{ t('v5.contacts.remove') }}</el-button>
      </div>
      <el-button :disabled="f.items.length >= MAX" @click="add">{{ t('v5.contacts.add') }}</el-button>
      <p v-if="error" class="err small">{{ error }}</p>
    </section>

    <el-button type="primary" native-type="submit" :loading="saving">{{ t('common.save') }}</el-button>
  </el-form>
</template>

<style scoped src="./settings.css"></style>
<style scoped>
.full {
  width: 100%;
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}
.kind {
  width: 130px;
}
.label {
  width: 150px;
}
.value {
  width: 200px;
}
.url {
  flex: 1;
  min-width: 220px;
}
.err {
  color: var(--el-color-danger);
}
</style>
