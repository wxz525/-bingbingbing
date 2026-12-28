<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { listMarketAssets } from '@/api/market'
import { fetchAlerts } from '@/api/pipeline'
import AlertSummaryBar from '@/components/AlertSummaryBar.vue'
import AlertWorkspacePanel from '@/components/AlertWorkspacePanel.vue'
import MarketAlertPopover from '@/components/MarketAlertPopover.vue'
import MarketStatePanel from '@/components/MarketStatePanel.vue'
import {
  useMarketAlertLink,
  type AlertTypeKey,
  type MarketAlertRecord,
} from '@/composables/useMarketAlertLink'
import {
  assets as riskAssets,
  errorMessage as riskError,
  events as riskEvents,
  loadAll as loadRiskEvents,
  loading as riskLoading,
} from '@/composables/useMarketRiskEvents'
import { useMarketSocket } from '@/composables/useMarketSocket'
import type { MarketAsset } from '@/types/market'
import type { PipelineAlert } from '@/types/pipeline'
import { mergeAlertSources, type WorkspaceAlert } from '@/utils/alertWorkspace'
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
  (event: 'asset-change', name: string): void
}>()

const TABS: { key: MonitorView; label: string }[] = [
  { key: 'market', label: '行情走势' },
  { key: 'risk', label: '风险监测' },
]

function selectTab(key: MonitorView): void {
  emit('update:view', key)
}

const ADMIN_ALERT_LIMIT = 50

const { status, attempt, alerts, quotes, pipelineState, subscribe } = useMarketSocket()
const { selectedAlert, locateStatus, locateMessage, selectAlert } = useMarketAlertLink()

const assets = ref<MarketAsset[]>([])
const pipelineAlerts = ref<PipelineAlert[]>([])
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

/**
 * 右上角「异动监测」悬浮窗的唯一数据归并入口：
 * 落库预警（权威）+ WebSocket 价格异动 + 本地滚动波动率事件，按业务键去重后排序。
 * 被落库版本覆盖的即时/本地记录不会重复出现。
 */
const alertRecords = computed<MarketAlertRecord[]>(() =>
  mergeAlertSources({
    pipeline: pipelineAlerts.value,
    socket: alerts.value,
    quotes: quotes.value,
    riskEvents: riskEvents.value,
  }),
)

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

function ruleTypeKey(rule: string): AlertTypeKey {
  switch (rule) {
    case 'VOL_SPIKE':
      return 'volatility'
    case 'DRAWDOWN':
      return 'drawdown'
    case 'STATE_SHIFT':
      return 'state'
    default:
      return 'price'
  }
}

function onSelectAlert(record: MarketAlertRecord): void {
  if (record.isMarket) {
    return
  }
  selectAlert(record)
  emit('asset-change', record.assetName)
  selectTab('market')
}

/** 工作区预警行 → 行情走势定位；市场级事件没有资产，面板已禁止点击。 */
function onLocate(alert: WorkspaceAlert): void {
  if (alert.isMarket) {
    return
  }
  const asset = assets.value.find((item) => item.name === alert.asset)
  selectAlert({
    id: alert.id,
    assetName: alert.asset,
    windCode: asset?.wind_code ?? null,
    triggerDate: alert.date,
    typeKey: ruleTypeKey(alert.rule),
    triggerValue: alert.value ?? 0,
    threshold: alert.threshold ?? 0,
  })
  emit('asset-change', alert.asset)
  selectTab('market')
}

async function loadPipelineAlerts(): Promise<void> {
  try {
    const response = await fetchAlerts({ limit: ADMIN_ALERT_LIMIT, order: 'risk' })
    pipelineAlerts.value = response.items
  } catch {
    // 悬浮窗保持已有数据；工作区面板会独立展示错误与重试。
  }
}

function retryLoad(): void {
  void loadRiskEvents()
  void loadPipelineAlerts()
}

/** 点击事件行会切到行情走势；定位失败时用轻提示兜底（面板已随 tab 切换隐藏）。 */
watch(locateStatus, (value) => {
  if (value === 'not-found' || value === 'load-error') {
    ElMessage.warning(locateMessage.value || '未找到对应行情数据，无法定位事件日期')
  }
})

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
  void loadPipelineAlerts()
})
</script>

<template>
  <div class="monitor" :class="{ 'monitor--quotes': props.view === 'market' }">
    <header class="monitor__head">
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
            :title="total ? `共 ${total} 条异动（落库预警 / 价格异动 / 波动率异常）` : '当前监测范围内暂无异动'"
          >
            <span class="monitor__live-dot" aria-hidden="true"></span>
            <span class="monitor__live-text">{{ liveLabel }}</span>
            <span v-if="total" class="monitor__live-alert">{{ total }} 条</span>
          </div>
        </template>
      </MarketAlertPopover>
    </header>

    <nav class="monitor__tabs section-switch" aria-label="市场监控子栏目">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        class="monitor-tab"
        :aria-pressed="props.view === tab.key"
        :class="{ 'monitor-tab--active': props.view === tab.key }"
        @click="selectTab(tab.key)"
      >
        <span class="monitor-tab__label">{{ tab.label }}</span>
      </button>
    </nav>

    <div v-show="props.view === 'market'" class="monitor__market">
      <MarketDashboardView :initial-asset="props.initialAsset" @open-research="emit('open-research', $event)" />
    </div>
    <div v-if="props.view === 'risk'" class="monitor__market">
      <AlertSummaryBar />
      <AlertWorkspacePanel
        :selected-id="selectedAlert ? selectedAlert.id : null"
        :locate-status="locateStatus"
        :locate-message="locateMessage"
        @locate="onLocate"
      />
      <RiskMonitorView />
      <MarketStatePanel :live-state="pipelineState" />
    </div>
  </div>
</template>

<style scoped>
.monitor {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.monitor__market {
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

@media (min-width: 961px) {
  .monitor--quotes {
    position: relative;
  }

  .monitor--quotes .monitor__head {
    position: absolute;
    top: 0;
    right: 0;
    z-index: 1;
  }

  .monitor--quotes :deep(.market-view__title) {
    padding-right: 180px;
    overflow-wrap: anywhere;
  }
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

</style>
