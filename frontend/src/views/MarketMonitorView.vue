<script setup lang="ts">
import { computed, onMounted } from 'vue'

import { listMarketAssets } from '@/api/market'
import { useMarketSocket } from '@/composables/useMarketSocket'
import MarketDashboardView from '@/views/MarketDashboardView.vue'
import RiskMonitorView from '@/views/RiskMonitorView.vue'

type MonitorView = 'market' | 'risk'

const props = withDefaults(
  defineProps<{
    view?: MonitorView
    initialAsset?: string | null
  }>(),
  { view: 'market', initialAsset: null },
)

const emit = defineEmits<{
  (event: 'update:view', view: MonitorView): void
  (event: 'open-research', key: string | null): void
}>()

const TABS: { key: MonitorView; label: string; hint: string }[] = [
  { key: 'market', label: '行情走势', hint: '资产走势 · 多资产对比 · 区间排行' },
  { key: 'risk', label: '风险监测', hint: '滚动波动率 · 历史异常 · 风险对比' },
]

function selectTab(key: MonitorView): void {
  emit('update:view', key)
}

const { status, attempt, alerts, subscribe } = useMarketSocket()

const liveLabel = computed(() => {
  switch (status.value) {
    case 'open':
      return '实时'
    case 'connecting':
      return '连接中'
    case 'reconnecting':
      return `重连中 ${attempt.value}`
    case 'closed':
      return '已断开'
    default:
      return ''
  }
})

const liveHint = computed(() => {
  if (alerts.value.length === 0) return ''
  return `最近异动：${alerts.value[0].message}`
})

onMounted(async () => {
  try {
    const response = await listMarketAssets()
    const names = response.items.slice(0, 10).map((item) => item.name)
    if (names.length > 0) subscribe(names, 10)
  } catch {
    // 行情接口不可用时保持未订阅状态，页面其余数据仍按 REST 加载。
  }
})
</script>

<template>
  <div class="monitor">
    <header class="monitor__head">
      <div>
        <h1 class="monitor__title">市场监控</h1>
      </div>
      <div
        v-if="liveLabel"
        class="monitor__live"
        :class="`monitor__live--${status}`"
        :title="liveHint"
      >
        <span class="monitor__live-dot" aria-hidden="true"></span>
        <span class="monitor__live-text">{{ liveLabel }}</span>
        <span v-if="alerts.length" class="monitor__live-alert">{{ alerts.length }} 条异动</span>
      </div>
    </header>

    <nav class="monitor__tabs" aria-label="市场监控子栏目">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        class="monitor-tab"
        :class="{ 'monitor-tab--active': props.view === tab.key }"
        @click="selectTab(tab.key)"
      >
        <span class="monitor-tab__label">{{ tab.label }}</span>
      </button>
    </nav>

    <div v-show="props.view === 'market'">
      <MarketDashboardView :initial-asset="props.initialAsset" @open-research="emit('open-research', $event)" />
    </div>
    <div v-if="props.view === 'risk'">
      <RiskMonitorView />
    </div>
  </div>
</template>

<style scoped>
.monitor {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.monitor__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
}

.monitor__live {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-panel-2);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.monitor__live-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-muted);
}

.monitor__live--open .monitor__live-dot {
  background: #2ea043;
  box-shadow: 0 0 0 3px rgba(46, 160, 67, 0.16);
}

.monitor__live--connecting .monitor__live-dot,
.monitor__live--reconnecting .monitor__live-dot {
  background: #d29922;
}

.monitor__live--closed .monitor__live-dot {
  background: #cf222e;
}

.monitor__live-alert {
  color: #d29922;
}

.monitor__title {
  margin: 6px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.monitor__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.monitor-tab {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.monitor-tab:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.monitor-tab--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-ring);
}

.monitor-tab__label {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text-primary);
}

.monitor-tab--active .monitor-tab__label {
  color: var(--select-text);
  font-weight: 600;
}

.monitor-tab__hint {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
</style>
