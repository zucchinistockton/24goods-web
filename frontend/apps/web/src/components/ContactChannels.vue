<script setup lang="ts">
/**
 * The other platforms a buyer can reach us on (owner 2026-12-11).
 *
 * Two uses, each switched on by the shop in the admin settings:
 *  - pre-sales: in the chat, before anything has been bought;
 *  - failure: on an order whose placement failed (the server also posts the list into the thread).
 *
 * The handle is the important part on mobile — it is one tap to copy. A link opens through the
 * same confirmation dialog as any link in chat, and the server only ever stores `https://` here.
 */
import { copyText, type ContactChannel } from '@24goods/shared'
import { useI18n } from 'vue-i18n'
import { confirmOpenLink, showFailToast, showToast } from '../ui'

const props = defineProps<{ items: ContactChannel[]; note?: string; title?: string }>()
const { t } = useI18n()

async function copy(item: ContactChannel) {
  const ok = await copyText(item.value || item.url)
  if (ok) showToast(t('contacts.copied'))
  else showFailToast(t('contacts.copyFailed'))
}
async function open(item: ContactChannel) {
  if (await confirmOpenLink(item.url)) window.open(item.url, '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <section v-if="props.items.length" class="contacts">
    <h3 class="title">{{ props.title || t('contacts.title') }}</h3>
    <p v-if="props.note" class="muted small note">{{ props.note }}</p>
    <ul class="list" role="list">
      <li v-for="(c, i) in props.items" :key="`${c.kind}-${i}`" class="row">
        <span class="name">{{ c.name }}</span>
        <span class="value">{{ c.value || c.url }}</span>
        <span class="acts">
          <button type="button" class="act" @click="copy(c)">{{ t('contacts.copy') }}</button>
          <button v-if="c.url" type="button" class="act" @click="open(c)">{{ t('contacts.open') }}</button>
        </span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.contacts {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--c-surface);
}
.title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}
.note {
  margin: 4px 0 0;
}
.list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}
.row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  border-top: 1px solid var(--c-line);
}
.row:first-child {
  border-top: 0;
}
.name {
  flex: none;
  font-size: 13px;
  font-weight: 600;
}
.value {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: var(--c-ink-2, inherit);
}
.acts {
  display: flex;
  flex: none;
  gap: 4px;
}
/* ≥44 px touch targets (AGENTS.md §4) */
.act {
  min-width: 44px;
  min-height: 44px;
  padding: 0 8px;
  border: 0;
  background: none;
  color: var(--c-accent-ink);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
</style>
