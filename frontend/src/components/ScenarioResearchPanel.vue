<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { getMarketSeries } from '@/api/market'
import CorrelationMatrixPanel from '@/components/CorrelationMatrixPanel.vue'
import type { MarketSeries } from '@/types/market'
import { isAbortError } from '@/utils/format'
import { validPoints, type Point } from '@/utils/marketOverview'
import {
  SCENARIO_KEYS,
  SCENARIO_META,
  computeScenarioSeries,
  scenarioEvents,
  scenarioPerformance,
  summarizeScenarios,
  type ScenarioKey,
  type ScenarioPoint,
} from '@/utils/scenarioAnalysis'

type RangeKey = '1y' | '3y' | 'all'

const BASE_OPTIONS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']
const PERFORMANCE_ASSETS = [
  '沪深300',
  '中证500',
  '创业板指',
  '恒生指数',
  '标普500',
  '纳斯达克100',
  'COMEX黄金期货',
  '比特币BTC',
]

const RANGES: { key: RangeKey; label: string; days: number | null }[] = [
  { key: '1y', label: '近1年', days: 366 },
  { key: '3y', label: '近3年', days: 1096 },
  { key: 'all', label: '全部', days: null },
]

const baseName = ref('沪深300')
const range = ref<RangeKey>('3y')
const selected = ref<ScenarioKey>('up-low')

const seriesMap = ref<Record<string, Point[]>>({})
const loading = ref(true)
const errorMessage = ref('')

let controller: AbortController | null = null

function sliceByDays(points: Point[], days: number): Point[] {
  if (!points.length) {
    return []
  }
  const lastDate = Date.parse(points[points.length - 1][0])
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const index = points.findIndex((point) => Date.parse(point[0]) >= cutoff)
  return index <= 0 ? points : points.slice(index)
}

async function load(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''

  try {
    const names = [...new Set([...BASE_OPTIONS, ...PERFORMANCE_ASSETS])]
    const responses = await Promise.all(
      names.map((name) => getMarketSeries(name, signal).catch(() => null)),
    )
    const map: Record<string, Point[]> = {}
    responses.forEach((item: MarketSeries | null, index) => {
      if (item) {
        map[names[index]] = validPoints(item.points)
      }
    })
    if (!map[baseName.value]?.length) {
      throw new Error('基准市场历史行情暂不可用')
    }
    seriesMap.value = map
    loading.value = false
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    loading.value = false
    errorMessage.value = error instanceof Error ? error.message : '市场情境数据加载失败'
  }
}

onMounted(load)

onBeforeUnmount(() => {
  controller?.abort()
})

const rangeOption = computed(
  () => RANGES.find((item) => item.key === range.value) ?? RANGES[1],
)

/** 用于建立阈值的计算区间：至少保留近三年历史，避免短区间样本不足 */
const historyPoints = computed(() => {
  const points = seriesMap.value[baseName.value] ?? []
  return range.value === 'all' ? points : sliceByDays(points, 1096)
})

const allScenario = computed<ScenarioPoint[]>(() => computeScenarioSeries(historyPoints.value))

function sliceScenario(series: ScenarioPoint[], days: number | null): ScenarioPoint[] {
  if (days === null || !series.length) {
    return series
  }
  const lastDate = Date.parse(series[series.length - 1].date)
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const index = series.findIndex((point) => Date.parse(point.date) >= cutoff)
  return index <= 0 ? series : series.slice(index)
}

const visible = computed(() => sliceScenario(allScenario.value, rangeOption.value.days))

const summary = computed(() => summarizeScenarios(visible.value))

const currentSummary = computed(
  () => summary.value.find((item) => item.key === selected.value) ?? null,
)

const events = computed(() => scenarioEvents(visible.value))

const classifiedCount = computed(
  () => visible.value.filter((point) => point.scenario !== null).length,
)

const scenarioDates = computed(() =>
  visible.value.filter((point) => point.scenario === selected.value).map((point) => point.date),
)

const rangeText = computed(() => {
  const list = visible.value
  if (!list.length) {
    return ''
  }
  return `${list[0].date} ~ ${list[list.length - 1].date}`
})

const performance = computed(() => {
  const list = PERFORMANCE_ASSETS.map((name) =>
    scenarioPerformance(name, seriesMap.value[name], visible.value, selected.value),
  )
  return [...list].sort((left, right) => {
    if (left.sufficient !== right.sufficient) {
      return left.sufficient ? -1 : 1
    }
    if (!left.sufficient) {
      return right.samples - left.samples
    }
    return (right.avgDailyReturn ?? 0) - (left.avgDailyReturn ?? 0)
  })
})

const maxAbsReturn = computed(() => {
  const values = performance.value
    .filter((item) => item.sufficient && item.avgDailyReturn !== null)
    .map((item) => Math.abs(item.avgDailyReturn as number))
  return values.length ? Math.max(...values) : 0
})

function barWidth(value: number | null): string {
  if (value === null || maxAbsReturn.value === 0) {
    return '0%'
  }
  return `${Math.min(50, (Math.abs(value) / maxAbsReturn.value) * 50)}%`
}

function scenarioClass(key: ScenarioKey): string {
  return `scenario--${key}`
}

function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '--'
  }
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function formatShare(value: number): string {
  return `${(value * 100).toFixed(1)}%`
}

function formatNumber(value: number): string {
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

/* ---------- 历史情境时间轴 ---------- */

const CHART_W = 1040
const CHART_H = 360
/**
 * left padding 需给 5~6 位数指数点位（例如 25,000）留足空间：
 * 7 字符 × 8px ≈ 56px 的 label 宽 + 10px 的 plot 区到 label 间距。
 * 用 96px 留出缓冲，避免最左端被 viewBox 裁切。
 */
const PAD = { left: 96, right: 24, top: 20, bottom: 40 }
const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

const timeline = computed(() => {
  const points = visible.value
  if (points.length < 2) {
    return null
  }
  const values = points.map((point) => point.price)
  const rawMin = Math.min(...values)
  const rawMax = Math.max(...values)
  const span = rawMax - rawMin || Math.max(Math.abs(rawMax) * 0.01, 1)
  const min = rawMin - span * 0.08
  const max = rawMax + span * 0.08

  const xFor = (index: number) => PAD.left + (index / (points.length - 1)) * plotWidth
  const yFor = (value: number) => PAD.top + (1 - (value - min) / (max - min)) * plotHeight
  const step = plotWidth / (points.length - 1)

  const line = points
    .map(
      (point, index) =>
        `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(point.price).toFixed(1)}`,
    )
    .join(' ')

  const bands = events.value
    .map((event) => {
      const startIndex = points.findIndex((point) => point.date === event.start)
      const endIndex = points.findIndex((point) => point.date === event.end)
      if (startIndex < 0 || endIndex < 0) {
        return null
      }
      return {
        key: event.key,
        x: xFor(startIndex),
        width: Math.max(2, xFor(endIndex) - xFor(startIndex) + step),
        days: event.days,
      }
    })
    .filter((item): item is NonNullable<typeof item> => item !== null)

  const yTicks = Array.from({ length: 4 }, (_, index) => {
    const value = min + ((max - min) * index) / 3
    return { y: yFor(value), text: formatNumber(value) }
  })

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const index = Math.round((points.length - 1) * ratio)
    return { x: xFor(index), text: points[index].date }
  })

  const rising = points[points.length - 1].price >= points[0].price

  return { points, xFor, yFor, line, bands, yTicks, xTicks, rising }
})

const hoverIndex = ref<number | null>(null)

function handleMove(event: MouseEvent): void {
  const target = event.currentTarget as SVGElement
  const rect = target.getBoundingClientRect()
  const points = visible.value
  if (!rect.width || points.length < 2) {
    return
  }
  const ratio = (event.clientX - rect.left) / rect.width
  const index = Math.round(
    ((ratio * CHART_W - PAD.left) / plotWidth) * (points.length - 1),
  )
  hoverIndex.value = Math.min(Math.max(index, 0), points.length - 1)
}

function clearHover(): void {
  hoverIndex.value = null
}

const hoverPoint = computed(() => {
  const chart = timeline.value
  const index = hoverIndex.value
  if (!chart || index === null || !chart.points[index]) {
    return null
  }
  const point = chart.points[index]
  return {
    date: point.date,
    price: point.price,
    ret: point.ret,
    vol: point.vol,
    threshold: point.threshold,
    scenario: point.scenario ? SCENARIO_META[point.scenario].label : '未分类',
    x: chart.xFor(index),
    y: chart.yFor(point.price),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(point.price) / CHART_H) * 100,
  }
})

function resetHover(): void {
  hoverIndex.value = null
}
</script>

<template>
  <div class="scenario-research">
    <header class="scenario-research__head">
      <div>
        <h2 class="scenario-research__title">历史情境分析</h2>
        <p class="scenario-research__subtitle">
          按滚动 40 日涨跌与波动率划分四类情境，仅描述历史表现，不预测未来。
        </p>
      </div>
      <span class="scenario-research__badge">规则型 · 非模型预测</span>
    </header>

    <div v-if="errorMessage" class="scenario-research__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="load">重新加载</button>
    </div>

    <div class="scenario-toolbar">
      <div class="scenario-toolbar__field">
        <span class="scenario-toolbar__label">基准市场</span>
        <el-select v-model="baseName" class="scenario-toolbar__select" @change="resetHover">
          <el-option v-for="name in BASE_OPTIONS" :key="name" :label="name" :value="name" />
        </el-select>
      </div>
      <div class="scenario-toolbar__field">
        <span class="scenario-toolbar__label">研究时间范围</span>
        <div class="scenario-toolbar__ranges" role="group" aria-label="研究时间范围">
          <button
            v-for="item in RANGES"
            :key="item.key"
            type="button"
            class="range-button"
            :class="{ 'range-button--active': range === item.key }"
            @click="range = item.key; resetHover()"
          >
            {{ item.label }}
          </button>
        </div>
      </div>
      <span class="scenario-toolbar__meta">
        {{ rangeText }} · 已分类 {{ classifiedCount }} 个交易日
      </span>
    </div>

    <div v-if="loading" class="scenario-research__empty">历史行情加载中</div>
    <div v-else-if="!visible.length" class="scenario-research__empty">
      所选区间内的历史样本不足，暂无法生成情境标签
    </div>
    <template v-else>
      <section class="overview">
        <div class="overview__grid">
          <button
            v-for="item in summary"
            :key="item.key"
            type="button"
            class="scenario-card"
            :class="[scenarioClass(item.key), { 'scenario-card--active': selected === item.key }]"
            @click="selected = item.key; resetHover()"
          >
            <span class="scenario-card__label">{{ item.label }}</span>
            <span class="scenario-card__share">{{ formatShare(item.share) }}</span>
            <span class="scenario-card__meta">
              {{ item.dayCount }} 个交易日 · {{ item.eventCount }} 段连续事件
            </span>
            <span class="scenario-card__meta">
              平均持续 {{ item.avgDuration.toFixed(1) }} 日
            </span>
          </button>
        </div>

        <p class="overview__calc">
          计算口径：R(t) = P(t) / P(t-40) - 1；Vol(t) = Std(日收益, 40) × √252；
          波动率阈值取截至前一交易日的扩展历史中位数（至少 60 个波动率样本）。
          收益率为 0、阈值样本不足或数据缺失的交易日不生成标签，也不计入占比。
        </p>
      </section>

      <section class="timeline">
        <div class="panel-head">
          <div>
            <h3 class="panel-head__title">历史情境时间轴 · {{ baseName }}</h3>
            <p class="panel-head__hint">
              背景色带表示历史情境，价格线颜色表示所选区间整体涨跌；两者口径不同。
            </p>
          </div>
          <div class="timeline__legend">
            <span
              v-for="key in SCENARIO_KEYS"
              :key="key"
              class="timeline__legend-item"
              :class="scenarioClass(key)"
            >
              <i class="timeline__swatch"></i>
              {{ SCENARIO_META[key].label }}
            </span>
          </div>
        </div>

        <div v-if="!timeline" class="scenario-research__empty">样本不足，暂无法绘制时间轴</div>
        <div v-else class="timeline__chart">
          <svg
            :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
            class="timeline-chart"
            role="img"
            :aria-label="`${baseName} 历史情境时间轴`"
            @mousemove="handleMove"
            @mouseleave="clearHover"
          >
            <rect
              v-for="(band, index) in timeline.bands"
              :key="`band-${index}`"
              :x="band.x"
              :y="PAD.top"
              :width="band.width"
              :height="plotHeight"
              class="timeline-chart__band"
              :class="scenarioClass(band.key)"
            />

            <line
              v-for="(tick, index) in timeline.yTicks"
              :key="`gy-${index}`"
              :x1="PAD.left"
              :x2="CHART_W - PAD.right"
              :y1="tick.y"
              :y2="tick.y"
              class="timeline-chart__grid"
            />
            <text
              v-for="(tick, index) in timeline.yTicks"
              :key="`ty-${index}`"
              :x="PAD.left - 10"
              :y="tick.y + 4"
              class="timeline-chart__tick"
              text-anchor="end"
            >
              {{ tick.text }}
            </text>
            <text
              v-for="(tick, index) in timeline.xTicks"
              :key="`tx-${index}`"
              :x="tick.x"
              :y="CHART_H - 12"
              class="timeline-chart__tick"
              :text-anchor="index === 0 ? 'start' : index === timeline.xTicks.length - 1 ? 'end' : 'middle'"
            >
              {{ tick.text }}
            </text>

            <path
              :d="timeline.line"
              class="timeline-chart__line"
              :class="timeline.rising ? 'timeline-chart__line--up' : 'timeline-chart__line--down'"
            />

            <line
              v-if="hoverPoint"
              :x1="hoverPoint.x"
              :x2="hoverPoint.x"
              :y1="PAD.top"
              :y2="CHART_H - PAD.bottom"
              class="timeline-chart__crosshair"
            />
            <circle
              v-if="hoverPoint"
              :cx="hoverPoint.x"
              :cy="hoverPoint.y"
              r="4.5"
              class="timeline-chart__dot"
            />
          </svg>

          <div
            v-if="hoverPoint"
            class="timeline-chart__tooltip"
            :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }"
          >
            <span class="timeline-chart__tooltip-date">{{ hoverPoint.date }}</span>
            <span class="timeline-chart__tooltip-price">{{ formatNumber(hoverPoint.price) }}</span>
            <span class="timeline-chart__tooltip-meta">
              40 日收益 {{ formatPercent(hoverPoint.ret) }} · 年化波动 {{ formatPercent(hoverPoint.vol) }}
            </span>
            <span class="timeline-chart__tooltip-meta">情境：{{ hoverPoint.scenario }}</span>
          </div>
        </div>
      </section>

      <section class="performance">
        <div class="panel-head">
          <div>
            <h3 class="panel-head__title">
              不同资产在「{{ SCENARIO_META[selected].label }}」下的表现
            </h3>
            <p class="panel-head__hint">
              使用情境标签当日的资产日收益做同日统计，属于事后描述性分析，不代表未来收益预测；
              样本少于 20 个交易日时显示样本不足。
            </p>
          </div>
          <span class="data-hint">
            {{ currentSummary?.dayCount ?? 0 }} 个情境交易日 · 样本随资产交易日对齐
          </span>
        </div>

        <div class="performance__head-row">
          <span>资产</span>
          <span class="performance__bar-head">平均日收益（红涨绿跌）</span>
          <span>日波动</span>
          <span>正收益占比</span>
          <span>样本</span>
        </div>

        <ul class="performance__list">
          <li v-for="item in performance" :key="item.name" class="performance-row">
            <span class="performance-row__name">{{ item.name }}</span>
            <span class="performance-row__bar">
              <span class="performance-row__zero"></span>
              <span
                v-if="item.sufficient"
                class="performance-row__fill"
                :class="(item.avgDailyReturn ?? 0) >= 0 ? 'performance-row__fill--up' : 'performance-row__fill--down'"
                :style="{ width: barWidth(item.avgDailyReturn) }"
              ></span>
            </span>
            <span class="performance-row__value" :class="item.sufficient ? ((item.avgDailyReturn ?? 0) >= 0 ? 'is-up' : 'is-down') : 'is-flat'">
              {{ item.sufficient ? formatPercent(item.avgDailyReturn) : '样本不足' }}
            </span>
            <span class="performance-row__cell">
              {{ item.sufficient ? formatPercent(item.dailyVolatility) : '--' }}
            </span>
            <span class="performance-row__cell">
              {{ item.sufficient && item.positiveRatio !== null ? `${(item.positiveRatio * 100).toFixed(0)}%` : '--' }}
            </span>
            <span class="performance-row__cell">{{ item.samples }} 天</span>
          </li>
        </ul>
      </section>

      <section class="scenario-corr">
        <div class="panel-head">
          <div>
            <h3 class="panel-head__title">情境相关性</h3>
            <p class="panel-head__hint">
              仅使用「{{ SCENARIO_META[selected].label }}」情境交易日的资产日收益计算相关性；
              样本不足时不对矩阵做强行计算。情境模式下不展示滚动相关性。
            </p>
          </div>
          <span class="data-hint">{{ scenarioDates.length }} 个情境交易日</span>
        </div>

        <div v-if="scenarioDates.length < 20" class="scenario-research__empty">
          当前情境的有效样本少于 20 个交易日，暂不展示相关性矩阵
        </div>
        <CorrelationMatrixPanel
          v-else
          :restrict-dates="scenarioDates"
          :scope-label="`${SCENARIO_META[selected].label} · ${scenarioDates.length} 天`"
          :show-rolling="false"
        />
      </section>

      <p class="scenario-research__foot">
        以上结果均由前端基于真实历史行情派生，与后端模型结果相互独立；
        正式市场状态模型接入后可替换状态数据来源。
      </p>
    </template>
  </div>
</template>

<style scoped>
.scenario-research {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.scenario-research__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.scenario-research__title {
  margin: 6px 0 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.scenario-research__subtitle {
  margin: 8px 0 0;
  max-width: 760px;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-secondary);
}

.scenario-research__badge {
  padding: 5px 12px;
  border: 1px solid var(--gold);
  border-radius: 999px;
  color: var(--gold);
  font-size: var(--fs-aux);
  font-weight: 600;
  white-space: nowrap;
}

.scenario-research__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  border: 1px solid var(--up);
  border-radius: var(--radius-panel);
  background: var(--up-soft);
  font-size: var(--fs-small);
}

.scenario-research__error p {
  margin: 0;
}

.link-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.scenario-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 18px 26px;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
}

.scenario-toolbar__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.scenario-toolbar__label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.scenario-toolbar__select {
  width: 190px;
}

.scenario-toolbar__ranges {
  display: inline-flex;
}

.range-button {
  padding: 7px 14px;
  border: 1px solid var(--border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
}

.range-button + .range-button {
  margin-left: -1px;
}

.range-button:first-child {
  border-radius: var(--radius-control) 0 0 var(--radius-control);
}

.range-button:last-child {
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.range-button--active {
  position: relative;
  z-index: 1;
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.scenario-toolbar__meta {
  margin-left: auto;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.scenario-research__empty {
  padding: 36px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.overview {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.overview__grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.scenario-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-top: 3px solid var(--scenario-color);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.scenario-card:hover {
  background: var(--bg-hover);
}

.scenario-card--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-ring);
}

.scenario--up-low {
  --scenario-color: var(--up);
  --scenario-fill: var(--scenario-up-low);
}

.scenario--up-high {
  --scenario-color: var(--up);
  --scenario-fill: var(--scenario-up-high);
}

.scenario--down-low {
  --scenario-color: var(--down);
  --scenario-fill: var(--scenario-down-low);
}

.scenario--down-high {
  --scenario-color: var(--down);
  --scenario-fill: var(--scenario-down-high);
}

.scenario-card__label {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.scenario-card--active .scenario-card__label {
  color: var(--select-text);
}

.scenario-card__share {
  font-size: var(--fs-metric);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.1;
  color: var(--scenario-color);
}

.scenario-card__meta {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.overview__calc {
  margin: 0;
  padding: 10px 14px;
  border-left: 2px solid var(--select-border);
  background: var(--bg-panel-2);
  font-size: var(--fs-aux);
  line-height: 1.7;
  color: var(--text-muted);
}

.timeline,
.performance,
.scenario-corr {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.panel-head__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.panel-head__hint {
  margin: 6px 0 0;
  max-width: 760px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.timeline__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 13px;
  color: var(--text-secondary);
}

.timeline__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.timeline__swatch {
  width: 16px;
  height: 10px;
  border: 1px solid var(--scenario-color);
  border-radius: 2px;
  background: var(--scenario-fill);
}

.timeline__chart {
  position: relative;
}

.timeline-chart {
  display: block;
  width: 100%;
  height: auto;
}

.timeline-chart__band {
  fill: var(--scenario-fill);
}

.timeline-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.timeline-chart__tick {
  fill: var(--chart-axis);
  font-size: 15px;
}

.timeline-chart__line {
  fill: none;
  stroke-width: 2.2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.timeline-chart__line--up {
  stroke: var(--up);
}

.timeline-chart__line--down {
  stroke: var(--down);
}

.timeline-chart__crosshair {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.timeline-chart__dot {
  fill: var(--select-border);
  stroke: var(--bg-panel);
  stroke-width: 2;
}

.timeline-chart__tooltip {
  position: absolute;
  transform: translate(-50%, calc(-100% - 12px));
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 12px;
  border-radius: var(--radius-control);
  background: var(--chart-tooltip-bg);
  color: var(--chart-tooltip-text);
  font-size: var(--fs-aux);
  white-space: nowrap;
  pointer-events: none;
  box-shadow: var(--shadow-raised);
}

.timeline-chart__tooltip-date {
  color: var(--chart-tooltip-muted);
}

.timeline-chart__tooltip-price {
  font-size: var(--fs-small);
  font-weight: 600;
}

.timeline-chart__tooltip-meta {
  font-size: 13px;
  color: var(--chart-tooltip-muted);
}

.performance__head-row {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr) 90px 82px 70px;
  gap: 12px;
  padding: 0 8px 8px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-muted);
}

.performance__bar-head {
  text-align: center;
}

.performance__list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.performance-row {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr) 90px 82px 70px;
  align-items: center;
  gap: 12px;
  padding: 9px 8px;
  border-bottom: 1px solid var(--border);
}

.performance-row:last-child {
  border-bottom: 0;
}

.performance-row__name {
  font-size: var(--fs-small);
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.performance-row__bar {
  position: relative;
  height: 14px;
  border-radius: 7px;
  background: var(--bg-panel-2);
}

.performance-row__zero {
  position: absolute;
  left: 50%;
  top: 0;
  bottom: 0;
  width: 1px;
  background: var(--chart-zero);
}

.performance-row__fill {
  position: absolute;
  top: 2px;
  bottom: 2px;
  border-radius: 3px;
}

.performance-row__fill--up {
  left: 50%;
  background: var(--up);
}

.performance-row__fill--down {
  right: 50%;
  background: var(--down);
}

.performance-row__value {
  font-size: var(--fs-small);
  font-weight: 600;
  text-align: right;
}

.performance-row__cell {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  text-align: right;
}

.scenario-research__foot {
  margin: 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

@media (max-width: 1180px) {
  .overview__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .performance__head-row,
  .performance-row {
    grid-template-columns: 120px minmax(0, 1fr) 80px 70px 60px;
  }
}

@media (max-width: 760px) {
  .overview__grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .performance__head-row {
    display: none;
  }

  .performance-row {
    grid-template-columns: minmax(0, 1fr) 90px;
    row-gap: 4px;
  }

  .performance-row__bar {
    grid-column: 1 / -1;
    order: 3;
  }
}
</style>
