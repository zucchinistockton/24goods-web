<script setup lang="ts">
/**
 * Buyer-price calculator (issue #132 §3, ADR-062): staff type what a buyer should pay via one
 * channel; the list price that gives it (the shop's own fee rules, `buyerPriceFit`) is proposed and
 * only written into the price field when staff click. The stored price is still the list price and
 * the server still computes every total.
 */
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { buyerPriceFit, fromMinor, pricePoint, toMinor, type PaymentChannel } from '@24goods/shared'
import { apiV5 } from '../api'

defineProps<{ currency: string }>()
const emit = defineEmits<{ use: [price: string] }>()
const { t } = useI18n()

const channels = ref<PaymentChannel[]>([])
const channelId = ref('')
const target = ref('')
const loading = ref(false)
const failed = ref(false)

async function load() {
  if (channels.value.length || loading.value) return
  loading.value = true
  failed.value = false
  try {
    channels.value = await apiV5.site.paymentChannels()
    // default: the first channel that charges a fee (the one a fixed buyer price is about)
    channelId.value = (channels.value.find((c) => c.permille > 0) ?? channels.value[0])?.id ?? ''
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

const channel = computed(() => channels.value.find((c) => c.id === channelId.value) ?? null)
const targetMinor = computed(() => (/^\d{1,9}(\.\d{1,2})?$/.test(target.value.trim()) ? toMinor(target.value.trim()) : null))
const fit = computed(() => (channel.value && targetMinor.value !== null ? buyerPriceFit(targetMinor.value, channel.value.permille, channel.value.fee_whole === true) : null))
/** what the same list price costs via the other channels */
const others = computed(() => {
  const f = fit.value
  if (!f) return []
  return channels.value
    .filter((c) => c.id !== channelId.value)
    .map((c) => ({ id: c.id, label: c.label, rate: c.fee_rate, total: fromMinor(pricePoint(f.subtotal, c.permille, c.fee_whole === true).total) }))
})
</script>

<template>
  <el-popover placement="bottom-start" :width="380" trigger="click" @show="load">
    <template #reference>
      <el-button link type="primary" size="small" data-test="price-calc">{{ t('priceCalc.open') }}</el-button>
    </template>
    <div class="calc">
      <p class="muted small">{{ t('priceCalc.intro') }}</p>
      <p v-if="failed" class="warn small" role="alert">{{ t('priceCalc.loadFailed') }}</p>
      <el-form label-position="top" size="small" @submit.prevent>
        <el-form-item :label="t('priceCalc.target', { c: currency })">
          <el-input v-model="target" inputmode="decimal" placeholder="128.00" clearable />
        </el-form-item>
        <el-form-item :label="t('priceCalc.channel')">
          <el-select v-model="channelId" :loading="loading" style="width: 100%">
            <el-option v-for="c in channels" :key="c.id" :value="c.id" :label="`${c.label} (+${c.fee_rate}${c.fee_whole ? ', ' + t('priceCalc.whole') : ''})`" />
          </el-select>
        </el-form-item>
      </el-form>
      <template v-if="fit">
        <div class="result" role="status">
          <div>
            {{ t('priceCalc.listPrice') }} <strong class="mono">{{ fromMinor(fit.subtotal) }}</strong>
          </div>
          <div class="muted small">{{ t('priceCalc.breakdown', { list: fromMinor(fit.subtotal), fee: fromMinor(fit.fee), total: fromMinor(fit.total) }) }}</div>
          <div v-if="!fit.exact" class="warn small">
            {{ t('priceCalc.notExact', { below: fromMinor(fit.total), above: fromMinor(fit.above.total), aboveList: fromMinor(fit.above.subtotal) }) }}
          </div>
          <ul v-if="others.length" class="others small muted">
            <li v-for="o in others" :key="o.id">{{ t('priceCalc.other', { label: o.label, rate: o.rate, total: o.total }) }}</li>
          </ul>
        </div>
        <el-button type="primary" size="small" @click="emit('use', fromMinor(fit.subtotal))">{{ t('priceCalc.use') }}</el-button>
      </template>
      <p v-else-if="targetMinor !== null && channel" class="warn small">{{ t('priceCalc.tooSmall') }}</p>
    </div>
  </el-popover>
</template>

<style scoped>
.calc {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.result {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 8px;
}
.others {
  margin: 4px 0 0;
  padding-left: 18px;
}
.small {
  font-size: 12px;
  line-height: 1.4;
}
.warn {
  color: var(--el-color-warning-dark-2, var(--el-color-warning));
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
