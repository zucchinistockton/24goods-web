<script setup lang="ts">
import { useI18n } from 'vue-i18n'

/**
 * Anti-scam notice shown with every payment QR (issue #133 §5, triangle fraud): a scammer sends a
 * shop's QR code or pay link to a victim ("refund", "part-time job", "pay for me"). The notice sits
 * in the same card, directly above the QR, so a screenshot of the code carries it. It is never drawn
 * into the QR image itself: scanning must stay reliable.
 */
defineProps<{ orderNo: string; amount: string; store: string }>()
const { t } = useI18n()
</script>

<template>
  <div class="scam" role="note" data-testid="scam-notice">
    <p class="title">{{ t('pay.scam.title') }}</p>
    <p class="order">{{ t('pay.scam.order', { no: orderNo, amount }) }}</p>
    <p class="body">{{ t('pay.scam.body', { store }) }}</p>
  </div>
</template>

<style scoped>
.scam {
  padding: 10px 12px;
  text-align: left;
  background: var(--c-warn-soft);
  border: 1px solid var(--c-warning);
  border-radius: var(--radius-s);
  color: var(--c-warn-ink);
}
.scam p {
  margin: 0;
  font-size: 13px;
  line-height: 1.45;
}
.scam .title {
  font-weight: 700;
  font-size: 14px;
}
.scam .order {
  margin-top: 2px;
  font-variant-numeric: tabular-nums;
}
.scam .body {
  margin-top: 4px;
}
</style>
