<script setup lang="ts">
/**
 * Renders linkify() segments as Vue nodes (no raw HTML). A URL asks before it opens. An email,
 * order number or number is shown as underlined text (no icon: an icon next to a number read as a
 * label, owner 2026-12-11); a tap opens a small action sheet: Copy, Call (phone-like numbers),
 * Send email, View order and, where the app offers it, Search. A code span copies on tap.
 * UI-neutral: confirm / toast / search come from the injected SmartTextAdapter.
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { copyText } from '../../util'
import { isPhoneLike, linkify, type Segment } from '../linkify'
import { openExternal, useSmartTextAdapter } from '../smartText'
import './chat.css'

const props = defineProps<{ text: string | null | undefined; code?: boolean; viewOrder?: boolean }>()
const emit = defineEmits<{ openOrderNo: [orderNo: string] }>()
const { t } = useI18n()
const adapter = useSmartTextAdapter()

const segments = computed(() => linkify(props.text, { code: props.code }))

type Action = { key: string; label: string; href?: string; run?: () => void }
const active = ref<Segment | null>(null)
const sheet = ref<HTMLElement | null>(null)

function digits(seg: Segment): string {
  return seg.text.replace(/[\s-]/g, '')
}
async function copy(seg: Segment, toastKey: string) {
  const value = seg.kind === 'number' ? digits(seg) : seg.text
  const ok = await copyText(value)
  adapter.toast(ok ? t(toastKey) : t('common.copyFailed'))
}
async function openUrl(seg: Segment) {
  if (!seg.href) return
  if (await adapter.confirmOpenUrl(seg.href)) openExternal(seg.href)
}

const actions = computed<Action[]>(() => {
  const seg = active.value
  if (!seg) return []
  const out: Action[] = [{ key: 'copy', label: t('chat.smart.copy'), run: () => void copy(seg, `chat.smart.copied_${seg.kind}`) }]
  if (seg.kind === 'number' && isPhoneLike(seg.text)) out.push({ key: 'call', label: t('chat.smart.call'), href: `tel:${digits(seg)}` })
  if (seg.kind === 'email') out.push({ key: 'mail', label: t('chat.smart.mail'), href: `mailto:${seg.text}` })
  if (seg.kind === 'order_no' && props.viewOrder) out.push({ key: 'view', label: t('chat.order.view'), run: () => emit('openOrderNo', seg.text) })
  if (adapter.search) {
    const search = adapter.search
    out.push({ key: 'search', label: t('chat.smart.search'), run: () => search(seg.kind === 'number' ? digits(seg) : seg.text) })
  }
  return out
})
const title = computed(() => {
  const k = active.value?.kind
  return k === 'email' ? t('chat.smart.email') : k === 'order_no' ? t('chat.smart.orderNo') : t('chat.smart.number')
})

function open(seg: Segment) {
  active.value = seg
}
function close() {
  active.value = null
}
function pick(a: Action) {
  close()
  a.run?.()
}
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') close()
}
watch(active, async (seg) => {
  if (typeof document === 'undefined') return
  if (seg) {
    document.addEventListener('keydown', onKey)
    await nextTick()
    sheet.value?.querySelector<HTMLElement>('button, a')?.focus()
  } else {
    document.removeEventListener('keydown', onKey)
  }
})
onBeforeUnmount(() => {
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <span class="gc-smart">
    <template v-for="(seg, i) in segments" :key="i">
      <template v-if="seg.kind === 'text'">{{ seg.text }}</template>
      <template v-else-if="seg.kind === 'url'"
        ><button type="button" class="gc-chip gc-chip-url" :title="seg.href" @click="openUrl(seg)"
          ><span aria-hidden="true">🔗</span> {{ seg.host ?? seg.text }}</button
        ></template
      >
      <template v-else-if="seg.kind === 'code'"
        ><button type="button" class="gc-chip gc-chip-code" @click="copy(seg, 'chat.smart.copiedCode')">{{ seg.text }}</button></template
      >
      <template v-else
        ><button
          type="button"
          class="gc-detect"
          :class="`gc-detect-${seg.kind}`"
          aria-haspopup="dialog"
          :aria-expanded="active === seg"
          @click="open(seg)"
          >{{ seg.text }}</button
        ></template
      >
    </template>
    <Teleport v-if="active" to="body">
      <div class="gc-sheet-backdrop" @click.self="close">
        <div ref="sheet" class="gc-sheet" role="dialog" aria-modal="true" :aria-label="title">
          <div class="gc-sheet-head">
            <span class="gc-sheet-kind">{{ title }}</span>
            <span class="gc-sheet-value">{{ active.text }}</span>
          </div>
          <template v-for="a in actions" :key="a.key">
            <a v-if="a.href" class="gc-sheet-btn" :href="a.href" @click="close">{{ a.label }}</a>
            <button v-else type="button" class="gc-sheet-btn" @click="pick(a)">{{ a.label }}</button>
          </template>
          <button type="button" class="gc-sheet-btn gc-sheet-cancel" @click="close">{{ t('common.cancel') }}</button>
        </div>
      </div>
    </Teleport>
  </span>
</template>
