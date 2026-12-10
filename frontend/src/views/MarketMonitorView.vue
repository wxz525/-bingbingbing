<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listMarketAssets } from '@/api/market'
import MarketAlertPopover from '@/components/MarketAlertPopover.vue'
import MarketStatePanel from '@/components/MarketStatePanel.vue'
import { useMarketAlertLink } from '@/composables/useMarketAlertLink'
import {
  LEVEL_LABEL,
  assets as riskAssets,
  events as riskEvents,
  errorMessage as riskError,
  loadAll as loadRiskEvents,
  loading as riskLoading,
} from '@/composables/useMarketRiskEvents'
import { useMarketSocket } from '@/composables/useMarketSocket'
import type { MarketAsset } from '@/types/market'
import type { AlertLevel, MarketAlertRecord } from '@/composables/useMarketAlertLink'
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

const { status, attempt, alerts, quotes, pipelineState, pipelineAlerts, subscribe } = useMarketSocket()
const { selectedAlert, locateStatus, locateMessage, selectAlert } = useMarketAlertLink()

const assets = ref<MarketAsset[]>([])
const popoverVisible = ref(false)

// 行情数据基于历史日频（最新一根日线），不描述为“实时”。
const liveLabel = computed(() => {
  switch (status.value) {
    case 'connecting':
      return '连接中'
    case 'reconnecting':
      return `重连中 ${attempt.value}`
    case 'closed':
      return '已断开'
    default:
      return '异动监测'
  }
})

const LEVEL_RANK: Record<AlertLevel, number> = {
  high: 3,
  elevated: 2,
  warning: 1,
  watch: 0,
}

/**
 * 聚合两类真实异动：WebSocket 价格异动（|change_pct| ≥ 阈值）与
 * 风险监测模块的滚动波动率异常。排序：风险等级优先，其次触发日期倒序。
 */
const alertRecords = computed<MarketAlertRecord[]>(() => {
  const assetByName = new Map(assets.value.map((asset) => [asset.name, asset]))

  const socketRecords: MarketAlertRecord[] = alerts.value
    .map((alert): MarketAlertRecord => {
      const quote = quotes.value[alert.name]
      const asset = assetByName.get(alert.name)
      const triggerDate = quote?.date ?? asset?.end_date ?? ''
      return {
        id: `price:${alert.name}:${triggerDate}`,
        source: 'socket',
        assetName: alert.name,
        windCode: asset?.wind_code ?? null,
        category: asset?.category ?? quote?.category ?? null,
        typeKey: 'price',
        typeLabel: '价格异动',
        level: 'warning',
        levelLabel: '异动',
        triggerValue: alert.change_pct,
        triggerValueLabel: `${alert.change_pct >= 0 ? '+' : ''}${alert.change_pct.toFixed(2)}%`,
        threshold: alert.threshold,
        thresholdLabel: `${alert.threshold.toFixed(2)}%`,
        triggerDate,
        message: alert.message,
      }
    })
    .filter((record) => record.triggerDate !== '')

  const riskRecords: MarketAlertRecord[] = riskEvents.value.map((event): MarketAlertRecord => {
    const riskAsset = riskAssets.value.find((item) => item.name === event.asset)
    const asset = assetByName.get(event.asset)
    const days = event.days
    return {
      id: `risk:${event.id}`,
      source: 'risk',
      assetName: event.asset,
      windCode: riskAsset?.windCode ?? asset?.wind_code ?? null,
      category: event.category,
      typeKey: 'volatility',
      typeLabel: '波动率异常',
      level: event.level,
      levelLabel: LEVEL_LABEL[event.level],
      triggerValue: event.peakValue,
      triggerValueLabel: `${(event.peakValue * 100).toFixed(1)}%`,
      threshold: event.threshold,
      thresholdLabel: `${(event.threshold * 100).toFixed(1)}%`,
      triggerDate: event.peakDate,
      message: `滚动波动率高于历史 90% 分位${days > 1 ? `，连续 ${days} 个交易日` : ''}`,
      startDate: event.startDate,
      endDate: event.endDate,
      days,
    }
  })

  return [...socketRecords, ...riskRecords].sort((left, right) => {
    const rank = LEVEL_RANK[right.level] - LEVEL_RANK[left.level]
    if (rank !== 0) {
      return rank
    }
    if (left.triggerDate < right.triggerDate) {
      return 1
    }
    if (left.triggerDate > right.triggerDate) {
      return -1
    }
    return 0
  })
})

const total = computed(() => alertRecords.value.length)

const monitorDate = computed<string | null>(() => {
  const quoteDates = Object.values(quotes.value)
    .map((quote) => quote.date)
    .filter(Boolean)
  if (quoteDates.length) {
    return [...quoteDates].sort().slice(-1)[0]
  }
  const assetDates = assets.value.map((asset) => asset.end_date).filter(Boolean)
  if (assetDates.length) {
    return [...assetDates].sort().slice(-1)[0]
  }
  const riskDates = riskAssets.value.map((asset) => asset.lastDate).filter(Boolean)
  return riskDates.length ? [...riskDates].sort().slice(-1)[0] : null
})

const popoverLoading = computed(() => riskLoading.value && alertRecords.value.length === 0)
const popoverError = computed(() =>
  riskError.value && alertRecords.value.length === 0 ? riskError.value : null,
)

function onSelectAlert(record: MarketAlertRecord): void {
  selectAlert(record)
  selectTab('market')
}

function retryLoad(): void {
  void loadRiskEvents()
}

onMounted(async () => {
  try {
    const response = await listMarketAssets()
    assets.value = response.items
    const names = response.items.slice(0, 10).map((item) => item.name)
    if (names.length > 0) subscribe(names, 10)
  } catch {
    // 行情接口不可用时保持未订阅状态，页面其余数据仍按 REST 加载。
  }
  void loadRiskEvents()
})
</script>

<template>
  <div class="monitor">
    <header class="monitor__head">
      <div>
        <h1 class="monitor__title">市场监控</h1>
      </div>
      <MarketAlertPopover
        v-model:visible="popoverVisible"
        :records="alertRecords"
        :loading="popoverLoading"
        :error="popoverError"
        :selected-id="selectedAlert ? selectedAlert.id : null"
        :locate-status="locateStatus"
        :locate-message="locateMessage"
        :data-date="monitorDate"
        @select="onSelectAlert"
        @retry="retryLoad"
      >
        <template #reference>
          <div
            v-if="liveLabel"
            class="monitor__live"
            :class="`monitor__live--${status}`"
            :title="total ? `共 ${total} 条异动（价格异动 / 波动率异常）` : '当前监测范围内暂无异动'"
          >
            <span class="monitor__live-dot" aria-hidden="true"></span>
            <span class="monitor__live-text">{{ liveLabel }}</span>
            <span v-if="total" class="monitor__live-alert">{{ total }} 条</span>
          </div>
        </template>
      </MarketAlertPopover>
    </header>

    <MarketStatePanel :live-state="pipelineState" :live-alerts="pipelineAlerts" />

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
