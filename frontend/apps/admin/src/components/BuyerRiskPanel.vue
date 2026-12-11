<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatDateTime, formatMoney, fromMinor } from '@24goods/shared'
import { apiV5 } from '../api'
import type { BuyerRisk } from '../api-v5'
import { useAuthStore } from '../stores/auth'
import { confirmBox, toastError, toastOk } from '../ui'

/**
 * Inbox buyer-risk panel (issue #133 §6, ADR-065): account, orders and the buyer's recent
 * addresses, from data the shop already stores. Full addresses and "Block" are admin-only (as in
 * the audit log); any staff member can suspend, as on the Users page.
 */
const props = defineProps<{ userId: string }>()
const { t, locale } = useI18n()
const auth = useAuthStore()
const risk = ref<BuyerRisk | null>(null)
const loading = ref(false)
const failed = ref(false)

async function load() {
  const id = props.userId
  loading.value = true
  failed.value = false
  try {
    const r = await apiV5.users.risk(id)
    if (props.userId === id) risk.value = r
  } catch {
    if (props.userId === id) {
      risk.value = null
      failed.value = true
    }
  } finally {
    loading.value = false
  }
}
watch(() => props.userId, () => void load(), { immediate: true })

const o = computed(() => risk.value?.orders ?? null)
const paidTotal = computed(() =>
  Object.entries(o.value?.paid_minor ?? {})
    .map(([cur, minor]) => formatMoney(fromMinor(BigInt(minor)), cur, locale.value))
    .join(' + '),
)
/** More unpaid (expired / cancelled) than paid orders: worth a look before quoting. */
const unpaidHeavy = computed(() => !!o.value && o.value.unpaid_closed >= 3 && o.value.unpaid_closed > o.value.paid)
const shared = computed(() => (risk.value?.addresses ?? []).some((a) => a.other_accounts > 0))

// ---- suspend (staff) ----
const sus = reactive({ open: false, reason: '', days: 7 /* 0 = no end */, busy: false })
async function suspend() {
  if (!risk.value || !sus.reason.trim()) return
  sus.busy = true
  try {
    const until = sus.days ? new Date(Date.now() + sus.days * 86400000).toISOString() : null
    await apiV5.users.suspend(risk.value.user.id, { reason: sus.reason.trim(), until })
    toastOk(t('v5.users.suspended'))
    sus.open = false
    await load()
  } catch (e) {
    toastError(e)
  } finally {
    sus.busy = false
  }
}
async function unsuspend() {
  if (!risk.value) return
  if (!(await confirmBox(t('v5.users.unsuspendConfirm', { who: risk.value.user.display_name })))) return
  try {
    await apiV5.users.unsuspend(risk.value.user.id)
    toastOk(t('v5.users.unsuspended'))
    await load()
  } catch (e) {
    toastError(e)
  }
}

// ---- block an address (admin) ----
const blk = reactive({ open: false, ip: '', days: 1 /* 0 = no end */, busy: false })
function openBlock(ip: string) {
  blk.ip = ip
  blk.days = 1
  blk.open = true
}
async function block() {
  blk.busy = true
  try {
    const expires_at = blk.days ? new Date(Date.now() + blk.days * 86400000).toISOString() : null
    const note = t('risk.blockNote', { who: risk.value?.user.display_name ?? '' }).slice(0, 200)
    await apiV5.blockedIps.add({ cidr: blk.ip, note, expires_at })
    toastOk(t('v5.users.blockAdded'))
    blk.open = false
    await load()
  } catch (e) {
    toastError(e)
  } finally {
    blk.busy = false
  }
}
</script>

<template>
  <div class="risk">
    <div v-if="loading && !risk" class="muted small">{{ t('common.loading') }}</div>
    <div v-else-if="failed" class="muted small">{{ t('risk.loadFail') }}</div>
    <template v-else-if="risk">
      <div class="pills">
        <el-tag size="small" :type="risk.user.is_instant ? 'warning' : 'info'" effect="plain">
          {{ risk.user.is_instant ? t('risk.guest') : t('risk.registered') }}
        </el-tag>
        <el-tag v-if="!risk.user.is_instant" size="small" :type="risk.user.email_verified ? 'success' : 'info'" effect="plain">
          {{ risk.user.email_verified ? t('risk.verified') : t('risk.unverified') }}
        </el-tag>
        <el-tag v-if="risk.user.status === 'suspended'" size="small" type="danger">{{ t('v5.users.st.suspended') }}</el-tag>
        <el-tag v-if="unpaidHeavy" size="small" type="warning">{{ t('risk.unpaidHeavy') }}</el-tag>
        <el-tag v-if="shared" size="small" type="warning">{{ t('risk.sharedNet') }}</el-tag>
      </div>
      <div class="muted small">{{ t('risk.since', { at: formatDateTime(risk.user.created_at, locale) }) }}</div>
      <div v-if="o" class="orders small">
        <span>{{ t('risk.paid', { n: o.paid }) }}</span>
        <span v-if="paidTotal" class="muted">({{ paidTotal }})</span>
        · <span>{{ t('risk.pending', { n: o.pending }) }}</span>
        · <span :class="{ warn: unpaidHeavy }">{{ t('risk.unpaidClosed', { n: o.unpaid_closed }) }}</span>
        <template v-if="o.manual_review"> · <span class="warn">{{ t('risk.review', { n: o.manual_review }) }}</span></template>
        <template v-if="o.refunded"> · <span>{{ t('risk.refunded', { n: o.refunded }) }}</span></template>
      </div>
      <div class="addr-title muted small">{{ t('risk.addresses', { d: risk.window_days }) }}</div>
      <div v-if="!risk.addresses.length" class="muted small">{{ t('risk.noAddresses') }}</div>
      <ul v-else class="addrs">
        <li v-for="a in risk.addresses" :key="a.masked + a.last_seen">
          <span class="mono">{{ a.ip ?? a.masked }}</span>
          <span class="muted small">{{ formatDateTime(a.last_seen, locale) }} · ×{{ a.events }}</span>
          <el-tag v-if="a.other_accounts" size="small" type="warning" effect="plain">{{ t('risk.others', { n: a.other_accounts }) }}</el-tag>
          <el-tag v-if="a.blocked" size="small" type="danger" effect="plain">{{ t('risk.blocked') }}</el-tag>
          <el-button v-else-if="auth.isAdmin && a.ip" link type="danger" size="small" @click="openBlock(a.ip)">{{ t('v5.users.block') }}</el-button>
        </li>
      </ul>
      <div v-if="risk.user_agent" class="ua muted small" :title="risk.user_agent">{{ risk.user_agent }}</div>
      <div class="acts">
        <el-button v-if="risk.user.status === 'suspended'" size="small" @click="unsuspend">{{ t('v5.users.unsuspend') }}</el-button>
        <el-button v-else size="small" type="danger" plain @click="sus.open = true">{{ t('v5.users.suspend') }}</el-button>
      </div>
    </template>

    <el-dialog v-model="sus.open" :title="t('v5.users.suspendTitle', { who: risk?.user.display_name ?? '' })" width="min(420px, 96vw)" append-to-body>
      <el-form label-position="top" @submit.prevent="suspend">
        <el-form-item :label="t('v5.users.reason')">
          <el-input v-model="sus.reason" maxlength="200" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('v5.users.untilLabel')">
          <el-radio-group v-model="sus.days">
            <el-radio-button :value="1">{{ t('risk.d1') }}</el-radio-button>
            <el-radio-button :value="7">{{ t('risk.d7') }}</el-radio-button>
            <el-radio-button :value="0">{{ t('v5.users.never') }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <div class="muted small">{{ t('v5.users.suspendHint') }}</div>
      </el-form>
      <template #footer>
        <el-button @click="sus.open = false">{{ t('common.cancel') }}</el-button>
        <el-button type="danger" :loading="sus.busy" :disabled="!sus.reason.trim()" @click="suspend">{{ t('v5.users.suspend') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="blk.open" :title="t('v5.users.blockIp')" width="min(420px, 96vw)" append-to-body>
      <p class="mono">{{ blk.ip }}</p>
      <el-radio-group v-model="blk.days">
        <el-radio-button :value="1">{{ t('risk.d1') }}</el-radio-button>
        <el-radio-button :value="7">{{ t('risk.d7') }}</el-radio-button>
        <el-radio-button :value="0">{{ t('v5.users.never') }}</el-radio-button>
      </el-radio-group>
      <p class="muted small">{{ t('risk.blockHint') }}</p>
      <template #footer>
        <el-button @click="blk.open = false">{{ t('common.cancel') }}</el-button>
        <el-button type="danger" :loading="blk.busy" @click="block">{{ t('v5.users.block') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.risk {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 10px;
}
.pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.orders .warn,
.orders .warn * {
  color: var(--el-color-warning);
}
.addr-title {
  margin-top: 4px;
}
.addrs {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.addrs li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.ua {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.acts {
  margin-top: 4px;
}
</style>
