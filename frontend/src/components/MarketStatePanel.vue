<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { ApiRequestError } from '@/api/http'
import {
  fetchAlerts,
  fetchLatestState,
  purgeDemoData,
  seedDemoData,
  submitReplay,
  waitForTask,
} from '@/api/pipeline'
import type { PipelineAlert, PipelineState, PipelineTask } from '@/types/pipeline'

const props = withDefaults(
  defineProps<{
    liveState?: PipelineState | null
    liveAlerts?: PipelineAlert[]
  }>(),
  { liveState: null, liveAlerts: () => [] },
)

const state = ref<PipelineState | null>(null)
const alerts = ref<PipelineAlert[]>([])
const lastTask = ref<PipelineTask | null>(null)
const loading = ref(false)
const busy = ref<'' | 'replay' | 'demo' | 'cleanup'>('')
const error = ref('')
const message = ref('')

const labelText = computed(() => state.value?.details.label_text ?? state.value?.label ?? '')
const confidenceText = computed(() =>
  state.value ? `${(state.value.confidence * 100).toFixed(0)}%` : '--',
)
const breadthText = computed(() => {
  const value = state.value?.breadth_20
  return value === null || value === undefined ? '--' : `${(value * 100).toFixed(0)}%`
})
const votes = computed(() => state.value?.details.votes ?? {})
const trendVotes = computed(() => votes.value.trend ?? {})
const volVotes = computed(() => votes.value.vol ?? {})
const assetRows = computed(() =>
  Object.entries(state.value?.details.assets ?? {})
    .map(([name, item]) => ({ name, ...item }))
    .sort((left, right) => (right.features.ret_20d ?? 0) - (left.features.ret_20d ?? 0)),
)

const TREND_LABELS: Record<string, string> = { bull: '上行', range: '震荡', bear: '下行', mixed: '分化' }
const VOL_LABELS: Record<string, string> = { high: '高波动', mid: '中波动', low: '低波动', mixed: '分化' }
const RULE_LABELS: Record<string, string> = {
  PRICE_MOVE: '价格异动',
  VOL_SPIKE: '波动率抬升',
  DRAWDOWN: '深度回撤',
  STATE_SHIFT: '状态切换',
}

const perfText = computed(() => {
  const result = lastTask.value?.result
  if (!result || !result.per_bar_ms) {
    return ''
  }
  const timing = result.per_bar_ms
  return `任务 #${lastTask.value?.id}：${result.bars_processed ?? 0} 根 bar，端到端 ${Math.round(
    result.duration_ms ?? 0,
  )} ms，单 bar p50 ${timing.p50} ms / p95 ${timing.p95} ms，新增预警 ${result.alerts_created ?? 0} 条`
})

function percent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return '--'
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function levelClass(level: string): string {
  return level === 'high' ? 'state-panel__alert--high' : 'state-panel__alert--warning'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    try {
      state.value = await fetchLatestState()
    } catch (err) {
      if (!(err instanceof ApiRequestError) || err.status !== 404) {
        throw err
      }
      state.value = null
    }
    const alertResponse = await fetchAlerts(8)
    alerts.value = alertResponse.items
  } catch (err) {
    error.value = err instanceof ApiRequestError ? err.message : '市场状态加载失败'
  } finally {
    loading.value = false
  }
}

async function runReplay(mode: 'replay' | 'demo'): Promise<void> {
  if (busy.value) return
  busy.value = mode
  error.value = ''
  message.value = mode === 'demo' ? '写入演示行情…' : '提交回放任务…'
  try {
    let assets: string[] | undefined
    if (mode === 'demo') {
      const seeded = await seedDemoData()
      assets = seeded.assets
      message.value = `已写入 ${seeded.rows} 行演示行情（${seeded.start_date} ~ ${seeded.end_date}），等待任务处理…`
    }
    const task = await submitReplay(120, assets, assets)
    message.value = `任务 #${task.id} 已入队（${task.status}）…`
    const finished = await waitForTask(task.id)
    lastTask.value = finished
    await load()
    message.value = perfText.value
  } catch (err) {
    error.value = err instanceof ApiRequestError ? err.message : '任务执行失败'
    message.value = ''
  } finally {
    busy.value = ''
  }
}

async function cleanupDemo(): Promise<void> {
  if (busy.value) return
  busy.value = 'cleanup'
  error.value = ''
  try {
    const summary = await purgeDemoData()
    message.value = `已清理演示资产 ${summary.assets} 个 / ${summary.rows} 行`
  } catch (err) {
    error.value = err instanceof ApiRequestError ? err.message : '清理演示数据失败'
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.liveState,
  (value) => {
    if (value) state.value = value
  },
)
watch(
  () => props.liveAlerts,
  (value) => {
    if (value && value.length) alerts.value = value.slice(0, 8)
  },
)

onMounted(load)
</script>

<template>
  <section class="state-panel">
    <header class="state-panel__head">
      <div>
        <h2 class="state-panel__title">市场状态识别</h2>
        <p class="state-panel__hint">
          后台 worker 按交易日计算 20 日趋势与波动率分位，核心资产投票得到状态标签；预警由价格异动、
          波动率抬升、深度回撤与状态切换四类规则生成，均落库后通过 REST / WebSocket 推送。
        </p>
      </div>
      <div class="state-panel__actions">
        <button
          type="button"
          class="state-panel__button"
          :disabled="busy !== ''"
          @click="runReplay('replay')"
        >
          {{ busy === 'replay' ? '回放中…' : '回放最近 120 日' }}
        </button>
        <button
          type="button"
          class="state-panel__button state-panel__button--ghost"
          :disabled="busy !== ''"
          @click="runReplay('demo')"
        >
          {{ busy === 'demo' ? '处理中…' : '演示数据回放' }}
        </button>
      </div>
    </header>

    <p v-if="message" class="state-panel__message">{{ message }}</p>
    <p v-if="error" class="state-panel__error">{{ error }}</p>
    <p v-if="loading && !state" class="state-panel__empty">加载市场状态…</p>
    <p v-else-if="!state" class="state-panel__empty">
      暂无状态快照。点击「回放最近 120 日」从真实行情计算，或先写入演示行情再回放。
    </p>

    <template v-else>
      <div class="state-panel__summary">
        <div class="state-panel__badge">
          <span class="state-panel__label">{{ labelText }}</span>
          <span class="state-panel__date">{{ state.trade_date }}</span>
        </div>
        <dl class="state-panel__metrics">
          <div>
            <dt>共识度</dt>
            <dd>{{ confidenceText }}（{{ state.details.consensus ?? 0 }}/{{ state.details.core_count ?? 0 }}）</dd>
          </div>
          <div>
            <dt>20 日广度</dt>
            <dd>{{ breadthText }}</dd>
          </div>
          <div>
            <dt>趋势票数</dt>
            <dd>
              <span v-for="(count, key) in trendVotes" :key="`t-${key}`" class="state-panel__vote">
                {{ TREND_LABELS[key] ?? key }} {{ count }}
              </span>
            </dd>
          </div>
          <div>
            <dt>波动票数</dt>
            <dd>
              <span v-for="(count, key) in volVotes" :key="`v-${key}`" class="state-panel__vote">
                {{ VOL_LABELS[key] ?? key }} {{ count }}
              </span>
            </dd>
          </div>
        </dl>
      </div>

      <div class="state-panel__grid">
        <div class="state-panel__block">
          <h3 class="state-panel__subtitle">资产明细（{{ assetRows.length }}）</h3>
          <div class="state-panel__table-wrap">
            <table class="state-panel__table">
              <thead>
                <tr>
                  <th>资产</th>
                  <th>20 日收益</th>
                  <th>年化波动</th>
                  <th>波动分位</th>
                  <th>60 日回撤</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in assetRows" :key="row.name">
                  <td>{{ row.name }}</td>
                  <td :class="(row.features.ret_20d ?? 0) >= 0 ? 'is-up' : 'is-down'">
                    {{ percent(row.features.ret_20d) }}
                  </td>
                  <td>{{ percent(row.features.vol_20, 1) }}</td>
                  <td>
                    {{ row.features.vol_pct_120 === null ? '--' : `${row.features.vol_pct_120.toFixed(0)}%` }}
                  </td>
                  <td :class="(row.features.drawdown_60 ?? 0) < 0 ? 'is-down' : ''">
                    {{ percent(row.features.drawdown_60) }}
                  </td>
                  <td>{{ row.label_text }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="state-panel__block">
          <h3 class="state-panel__subtitle">最新预警（{{ alerts.length }}）</h3>
          <p v-if="!alerts.length" class="state-panel__empty state-panel__empty--inline">
            当前窗口内没有触发预警
          </p>
          <ul v-else class="state-panel__alerts">
            <li v-for="alert in alerts" :key="alert.id" class="state-panel__alert" :class="levelClass(alert.level)">
              <div class="state-panel__alert-head">
                <span class="state-panel__alert-rule">{{ RULE_LABELS[alert.rule] ?? alert.rule }}</span>
                <span class="state-panel__alert-level">{{ alert.level === 'high' ? '高' : '提示' }}</span>
                <span class="state-panel__alert-date">{{ alert.trade_date }}</span>
              </div>
              <p class="state-panel__alert-text">{{ alert.message }}</p>
            </li>
          </ul>
        </div>
      </div>

      <footer class="state-panel__footer">
        <span v-if="perfText">{{ perfText }}</span>
        <span v-else>状态与预警已落库，WebSocket 每次推送会附带最新状态帧。</span>
        <button
          type="button"
          class="state-panel__link"
          :disabled="busy !== ''"
          @click="cleanupDemo"
        >
          清理演示数据
        </button>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.state-panel {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
}

.state-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.state-panel__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.state-panel__hint {
  margin: 6px 0 0;
  max-width: 640px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.state-panel__actions {
  display: flex;
  gap: 8px;
}

.state-panel__button {
  padding: 8px 14px;
  border: 1px solid var(--accent-border);
  border-radius: var(--radius-control);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: var(--fs-aux);
  font-weight: 600;
  cursor: pointer;
}

.state-panel__button--ghost {
  border-color: var(--border-strong);
  background: var(--bg-panel);
  color: var(--text-secondary);
}

.state-panel__button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.state-panel__message,
.state-panel__error {
  margin: 12px 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.state-panel__error {
  color: var(--danger);
}

.state-panel__empty {
  margin: 20px 0 0;
  padding: 24px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.state-panel__empty--inline {
  margin: 8px 0 0;
  padding: 12px 0;
}

.state-panel__summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 20px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.state-panel__badge {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 16px;
  border-radius: var(--radius-control);
  background: var(--select-bg);
  color: var(--select-text);
}

.state-panel__label {
  font-size: var(--fs-body);
  font-weight: 700;
}

.state-panel__date {
  font-size: var(--fs-aux);
}

.state-panel__metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  margin: 0;
}

.state-panel__metrics div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.state-panel__metrics dt {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.state-panel__metrics dd {
  margin: 0;
  font-size: var(--fs-body);
  color: var(--text-primary);
}

.state-panel__vote {
  margin-right: 6px;
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.state-panel__grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 20px;
  margin-top: 18px;
}

@media (max-width: 1024px) {
  .state-panel__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.state-panel__subtitle {
  margin: 0 0 8px;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text-primary);
}

.state-panel__table-wrap {
  max-height: 320px;
  overflow: auto;
}

.state-panel__table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-aux);
}

.state-panel__table th,
.state-panel__table td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--border);
  text-align: right;
  white-space: nowrap;
}

.state-panel__table th:first-child,
.state-panel__table td:first-child {
  text-align: left;
}

.state-panel__table th {
  position: sticky;
  top: 0;
  background: var(--bg-panel-2);
  color: var(--text-muted);
  font-weight: 500;
}

.state-panel__table .is-up {
  color: var(--up);
}

.state-panel__table .is-down {
  color: var(--down);
}

.state-panel__alerts {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  max-height: 320px;
  overflow: auto;
  list-style: none;
}

.state-panel__alert {
  padding: 8px 10px;
  border-left: 3px solid var(--warn);
  border-radius: var(--radius-control);
  background: var(--bg-panel);
}

.state-panel__alert--high {
  border-left-color: var(--danger);
}

.state-panel__alert-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.state-panel__alert-rule {
  font-weight: 600;
  color: var(--text-primary);
}

.state-panel__alert-date {
  margin-left: auto;
}

.state-panel__alert-text {
  margin: 4px 0 0;
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-secondary);
}

.state-panel__footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.state-panel__link {
  border: none;
  background: transparent;
  color: var(--text-muted);
  font-size: var(--fs-aux);
  text-decoration: underline;
  cursor: pointer;
}

.state-panel__link:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
