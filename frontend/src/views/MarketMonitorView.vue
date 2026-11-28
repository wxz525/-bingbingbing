<script setup lang="ts">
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
</script>

<template>
  <div class="monitor">
    <header class="monitor__head">
      <div>
        <p class="eyebrow">Market Monitoring</p>
        <h1 class="monitor__title">市场监控</h1>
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
        <span class="monitor-tab__hint">{{ tab.hint }}</span>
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
