<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { getMarketSeries } from '@/api/market'
import type { MarketSeries } from '@/types/market'
import { isAbortError } from '@/utils/format'
import {
  annualizedVolatility,
  maxDrawdown,
  rollingVolatility,
  validPoints,
  volatilityLevel,
  type Point,
} from '@/utils/marketOverview'

interface RiskAsset {
  name: string
  category: string
  lastDate: string
  currentVol: number | null
  percentile: number | null
  medianVol: number | null
  threshold: number | null
  drawdown: number | null
  volSeries: Point[]
}

type RiskLevel = 'watch' | 'elevated' | 'high'

interface RiskEventPoint {
  date: string
  value: number
  ratio: number
}

interface RiskEvent {
  id: string
  asset: string
  category: string
  level: RiskLevel
  startDate: string
  endDate: string
  days: number
  peakDate: string
  peakValue: number
  threshold: number
  points: RiskEventPoint[]
}

const RISK_ASSETS = [
  '沪深300',
  '中证500',
  '创业板指',
  '恒生指数',
  '标普500',
  '纳斯达克100',
  'COMEX黄金期货',
  'WTI原油',
  '美元指数DXY',
  '比特币BTC',
]

const assets = ref<RiskAsset[]>([])
const selectedName = ref('沪深300')
const loading = ref(true)
const errorMessage = ref('')
const focusDate = ref('')
const expandedIds = ref<string[]>([])
const showAll = ref(false)

let controller: AbortController | null = null

function percentileOf(value: number, sample: number[]): number | null {
  if (sample.length < 20) {
    return null
  }
  const below = sample.filter((item) => item <= value).length
  return (below / sample.length) * 100
}

function buildAsset(series: MarketSeries): RiskAsset {
  const points = validPoints(series.points)
  const volSeries = rollingVolatility(points, 20)
  const volValues = volSeries.map((item) => item[1])
  const currentVol = volValues.length
    ? volValues[volValues.length - 1]
    : annualizedVolatility(points.slice(-21))
  const sorted = [...volValues].sort((a, b) => a - b)
  const medianVol = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null
  const threshold = sorted.length ? sorted[Math.floor(sorted.length * 0.9)] : null
  const drawdown = maxDrawdown(points.slice(-250))
  return {
    name: series.name,
    category: series.category,
    lastDate: series.end_date,
    currentVol,
    percentile: currentVol === null ? null : percentileOf(currentVol, volValues),
    medianVol,
    threshold,
    drawdown: drawdown?.value ?? null,
    volSeries,
  }
}

async function loadAll(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''

  try {
    const seriesList = await Promise.all(
      RISK_ASSETS.map((name) => getMarketSeries(name, signal).catch(() => null)),
    )
    const built = seriesList
      .filter((item): item is MarketSeries => item !== null)
      .map(buildAsset)
      .filter((item) => item.currentVol !== null && item.volSeries.length > 40)

    if (!built.length) {
      throw new Error('历史行情序列不足，暂无法计算滚动波动率')
    }
    assets.value = built
    if (!built.some((item) => item.name === selectedName.value)) {
      selectedName.value = built[0].name
    }
    loading.value = false
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    loading.value = false
    errorMessage.value = error instanceof Error ? error.message : '风险监测数据加载失败'
  }
}

onMounted(loadAll)

onBeforeUnmount(() => {
  controller?.abort()
})

const selected = computed(
  () => assets.value.find((item) => item.name === selectedName.value) ?? null,
)

function onAssetChange(): void {
  focusDate.value = ''
}

function selectAsset(name: string): void {
  selectedName.value = name
  focusDate.value = ''
}

function levelOfRatio(ratio: number): RiskLevel {
  if (ratio >= 1.35) {
    return 'high'
  }
  if (ratio >= 1.15) {
    return 'elevated'
  }
  return 'watch'
}

/**
 * 严重度序：数值越小越严重。
 * 排序语义统一来源，避免 list.sort 临时翻转带来的歧义。
 */
const LEVEL_SEVERITY: Record<RiskLevel, number> = {
  high: 0,
  elevated: 1,
  watch: 2,
}

const LEVEL_LABEL: Record<RiskLevel, string> = {
  watch: '值得关注',
  elevated: '中高风险',
  high: '高风险',
}

/**
 * 将同一资产连续交易日突破同一阈值的异常合并为一个持续事件。
 * 事件只统计最近 260 个交易日结束的异常，展开后显示每日实际值与阈值倍数。
 */
const events = computed<RiskEvent[]>(() => {
  const list: RiskEvent[] = []
  for (const asset of assets.value) {
    const threshold = asset.threshold
    if (!threshold || threshold <= 0) {
      continue
    }
    const series = asset.volSeries
    const cutoff = series.length - 260

    const flush = (start: number, end: number): void => {
      if (start < 0 || end < 0 || end < cutoff) {
        return
      }
      const points = series.slice(start, end + 1).map(([date, value]) => ({
        date,
        value,
        ratio: value / threshold,
      }))
      const peak = points.reduce(
        (best, point) => (point.ratio > best.ratio ? point : best),
        points[0],
      )
      list.push({
        id: `${asset.name}-${series[start][0]}-${series[end][0]}`,
        asset: asset.name,
        category: asset.category,
        level: levelOfRatio(peak.ratio),
        startDate: series[start][0],
        endDate: series[end][0],
        days: end - start + 1,
        peakDate: peak.date,
        peakValue: peak.value,
        threshold,
        points,
      })
    }

    let runStart = -1
    for (let index = 0; index < series.length; index += 1) {
      const breach = series[index][1] >= threshold
      if (breach && runStart < 0) {
        runStart = index
      }
      if (!breach && runStart >= 0) {
        flush(runStart, index - 1)
        runStart = -1
      }
    }
    if (runStart >= 0) {
      flush(runStart, series.length - 1)
    }
  }
  return list.sort((left, right) => {
    // 第一键：严重度级别（越严重越靠前）
    const levelOrder = LEVEL_SEVERITY[left.level] - LEVEL_SEVERITY[right.level]
    if (levelOrder !== 0) {
      return levelOrder
    }
    // 第二键：同级内，峰值突破阈值的倍数越大越靠前
    const ratioDiff = right.peakValue / right.threshold - left.peakValue / left.threshold
    if (Math.abs(ratioDiff) > 1e-9) {
      return ratioDiff
    }
    // 第三键：同级同峰值倍数时，近的在前面
    return left.endDate < right.endDate ? 1 : -1
  })
})

function isExpanded(id: string): boolean {
  return expandedIds.value.includes(id)
}

function toggleEvent(id: string): void {
  expandedIds.value = isExpanded(id)
    ? expandedIds.value.filter((item) => item !== id)
    : [...expandedIds.value, id]
}

function focusEvent(event: RiskEvent): void {
  selectedName.value = event.asset
  focusDate.value = event.peakDate
}

function isFocused(event: RiskEvent): boolean {
  return selectedName.value === event.asset && focusDate.value === event.peakDate
}

function focusFromDialog(event: RiskEvent): void {
  focusEvent(event)
  showAll.value = false
}

const selectedLevel = computed(() => volatilityLevel(selected.value?.percentile ?? null))

function formatVol(value: number | null | undefined): string {
  return value === null || value === undefined ? '--' : `${(value * 100).toFixed(1)}%`
}

/** 风险分位排序：当前波动率历史分位由高到低 */
const riskRanking = computed(() =>
  [...assets.value]
    .filter((item) => item.percentile !== null)
    .sort((a, b) => (b.percentile ?? 0) - (a.percentile ?? 0)),
)

const CHART_W = 960
const CHART_H = 420
const PAD = { left: 66, right: 26, top: 26, bottom: 44 }

const chartPoints = computed(() => selected.value?.volSeries.slice(-750) ?? [])

const chartDomain = computed(() => {
  const values = chartPoints.value.map((point) => point[1])
  const threshold = selected.value?.threshold ?? null
  if (threshold !== null) {
    values.push(threshold)
  }
  if (!values.length) {
    return { min: 0, max: 1 }
  }
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 0.01
  return { min: Math.max(0, min - span * 0.15), max: max + span * 0.12 }
})

const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

function xFor(index: number): number {
  const count = chartPoints.value.length
  if (count <= 1) {
    return PAD.left + plotWidth / 2
  }
  return PAD.left + (index / (count - 1)) * plotWidth
}

function yFor(value: number): number {
  const { min, max } = chartDomain.value
  const span = max - min || 1
  return PAD.top + (1 - (value - min) / span) * plotHeight
}

const volPath = computed(() =>
  chartPoints.value
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(point[1]).toFixed(1)}`)
    .join(' '),
)

const thresholdY = computed(() =>
  selected.value?.threshold ? yFor(selected.value.threshold) : null,
)

const medianY = computed(() => (selected.value?.medianVol ? yFor(selected.value.medianVol) : null))

const anomalyDots = computed(() =>
  chartPoints.value
    .map((point, index) => ({ point, index }))
    .filter(({ point }) => selected.value?.threshold && point[1] >= selected.value.threshold)
    .map(({ point, index }) => ({
      date: point[0],
      value: point[1],
      x: xFor(index),
      y: yFor(point[1]),
    })),
)

const focusX = computed(() => {
  if (!focusDate.value) {
    return null
  }
  const index = chartPoints.value.findIndex((point) => point[0] === focusDate.value)
  return index < 0 ? null : xFor(index)
})

const yTicks = computed(() => {
  const { min, max } = chartDomain.value
  return Array.from({ length: 5 }, (_, index) => {
    const value = min + ((max - min) * index) / 4
    return { value, y: yFor(value), text: `${(value * 100).toFixed(0)}%` }
  })
})

const xTicks = computed(() => {
  const count = chartPoints.value.length
  if (!count) {
    return []
  }
  const ratios = [0, 0.2, 0.4, 0.6, 0.8, 1]
  const seen = new Set<number>()
  return ratios
    .map((ratio) => Math.round((count - 1) * ratio))
    .filter((index) => {
      if (seen.has(index)) {
        return false
      }
      seen.add(index)
      return true
    })
    .map((index) => ({ x: xFor(index), text: chartPoints.value[index][0] }))
})

const hoverIndex = ref<number | null>(null)

function handleMove(event: MouseEvent): void {
  const target = event.currentTarget as SVGElement
  const rect = target.getBoundingClientRect()
  if (!rect.width || !chartPoints.value.length) {
    return
  }
  const ratio = ((event.clientX - rect.left) / rect.width) * CHART_W
  const index = Math.round(((ratio - PAD.left) / plotWidth) * (chartPoints.value.length - 1))
  hoverIndex.value = Math.min(Math.max(index, 0), chartPoints.value.length - 1)
}

function clearHover(): void {
  hoverIndex.value = null
}

const hoverPoint = computed(() => {
  const index = hoverIndex.value
  if (index === null || !chartPoints.value[index]) {
    return null
  }
  const point = chartPoints.value[index]
  return {
    date: point[0],
    value: point[1],
    x: xFor(index),
    y: yFor(point[1]),
    left: (xFor(index) / CHART_W) * 100,
    top: (yFor(point[1]) / CHART_H) * 100,
    breach: selected.value?.threshold ? point[1] >= selected.value.threshold : false,
  }
})

const drawdownText = computed(() => {
  const value = selected.value?.drawdown
  return value === null || value === undefined ? '--' : `${(value * 100).toFixed(1)}%`
})
</script>

<template>
  <div class="risk">
    <header class="risk__head">
      <div>
        <h2 class="section-title">风险监测</h2>
        <p class="section-subtitle">滚动波动率与回撤分析，非实时预警。</p>
      </div>
      <div class="risk__legend">
        <span class="risk-chip risk-chip--watch">值得关注</span>
        <span class="risk-chip risk-chip--elevated">中高风险</span>
        <span class="risk-chip risk-chip--high">高风险</span>
      </div>
    </header>

    <div v-if="errorMessage" class="risk__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="loadAll">重新加载</button>
    </div>

    <div class="risk__body">
      <section class="vol-panel">
        <div class="vol-panel__top">
          <div class="vol-panel__asset">
            <el-select
              v-model="selectedName"
              size="large"
              class="vol-panel__select"
              placeholder="选择资产"
              @change="onAssetChange"
            >
              <el-option v-for="item in assets" :key="item.name" :label="item.name" :value="item.name" />
            </el-select>
            <span class="vol-panel__meta">
              {{ selected?.category ?? '--' }} · 数据截至 {{ selected?.lastDate ?? '--' }}
            </span>
          </div>

          <div class="vol-panel__metric">
            <span class="vol-panel__metric-label">当前年化波动率</span>
            <span class="vol-panel__metric-value">{{ formatVol(selected?.currentVol) }}</span>
            <span class="vol-panel__metric-meta">
              历史分位 {{ selected?.percentile === null || selected?.percentile === undefined ? '--' : `${selected.percentile.toFixed(0)}%` }}
              · {{ selectedLevel.label }}
            </span>
          </div>

          <div class="vol-panel__side">
            <div class="vol-panel__side-row">
              <span>历史中位波动</span>
              <b>{{ formatVol(selected?.medianVol) }}</b>
            </div>
            <div class="vol-panel__side-row">
              <span>90% 分位阈值</span>
              <b>{{ formatVol(selected?.threshold) }}</b>
            </div>
            <div class="vol-panel__side-row">
              <span>近一年最大回撤</span>
              <b>{{ drawdownText }}</b>
            </div>
          </div>
        </div>

        <div v-loading="loading" class="vol-panel__chart">
          <div v-if="!loading && !chartPoints.length" class="vol-panel__empty">
            该资产暂无足够的滚动波动率样本
          </div>
          <svg
            v-else-if="chartPoints.length"
            :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
            class="vol-chart"
            role="img"
            :aria-label="`${selectedName} 滚动波动率`"
            @mousemove="handleMove"
            @mouseleave="clearHover"
          >
            <line
              v-for="tick in yTicks"
              :key="`g-${tick.value}`"
              :x1="PAD.left"
              :x2="CHART_W - PAD.right"
              :y1="tick.y"
              :y2="tick.y"
              class="vol-chart__grid"
            />
            <text
              v-for="tick in yTicks"
              :key="`yt-${tick.value}`"
              :x="PAD.left - 10"
              :y="tick.y + 4"
              class="vol-chart__tick"
              text-anchor="end"
            >
              {{ tick.text }}
            </text>
            <text
              v-for="(tick, index) in xTicks"
              :key="`xt-${index}`"
              :x="tick.x"
              :y="CHART_H - 14"
              class="vol-chart__tick"
              text-anchor="middle"
            >
              {{ tick.text }}
            </text>

            <line
              v-if="medianY !== null"
              :x1="PAD.left"
              :x2="CHART_W - PAD.right"
              :y1="medianY"
              :y2="medianY"
              class="vol-chart__reference"
            />
            <line
              v-if="thresholdY !== null"
              :x1="PAD.left"
              :x2="CHART_W - PAD.right"
              :y1="thresholdY"
              :y2="thresholdY"
              class="vol-chart__threshold"
            />
            <text
              v-if="thresholdY !== null"
              :x="CHART_W - PAD.right"
              :y="thresholdY - 6"
              class="vol-chart__threshold-label"
              text-anchor="end"
            >
              历史 90% 分位
            </text>

            <path :d="volPath" class="vol-chart__line" />

            <circle
              v-for="(dot, index) in anomalyDots"
              :key="`dot-${index}`"
              :cx="dot.x"
              :cy="dot.y"
              r="3.4"
              class="vol-chart__dot"
            />

            <line
              v-if="focusX !== null"
              :x1="focusX"
              :x2="focusX"
              :y1="PAD.top"
              :y2="CHART_H - PAD.bottom"
              class="vol-chart__focus"
            />

            <g v-if="hoverPoint">
              <line
                :x1="hoverPoint.x"
                :x2="hoverPoint.x"
                :y1="PAD.top"
                :y2="CHART_H - PAD.bottom"
                class="vol-chart__crosshair"
              />
              <circle :cx="hoverPoint.x" :cy="hoverPoint.y" r="4" class="vol-chart__hover-dot" />
            </g>
          </svg>

          <div
            v-if="hoverPoint"
            class="vol-chart__tooltip"
            :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }"
          >
            <span class="vol-chart__tooltip-date">{{ hoverPoint.date }}</span>
            <span class="vol-chart__tooltip-value">{{ (hoverPoint.value * 100).toFixed(1) }}%</span>
            <span v-if="hoverPoint.breach" class="vol-chart__tooltip-flag">高于历史 90% 分位</span>
          </div>
        </div>

        <details class="vol-panel__method">
          <summary>指标说明（滚动窗口 / 年化口径 / 阈值）</summary>
          <p>
            滚动窗口 20 个交易日，年化波动率 = 日收益率标准差 × √252。
            参考阈值为该资产完整历史滚动波动率的 90% 分位，属于<strong>事后历史分析</strong>；
            若用于历史时点主动预警，应改用当时可得的扩展样本，本页未做该模拟。
            波动率超过阈值仅代表波动异常，不等同于未来亏损概率或确定性高风险预测。
          </p>
        </details>
      </section>

      <aside class="alert-panel">
        <div class="alert-panel__head">
          <div>
            <h3 class="alert-panel__title">风险预警</h3>
            <p class="alert-panel__subtitle">连续交易日异常已合并为持续事件</p>
          </div>
          <span class="alert-panel__count">{{ events.length }} 个事件</span>
        </div>

        <div v-if="loading" class="alert-panel__empty">计算中</div>
        <div v-else class="alert-panel__scroll">
          <ul v-if="events.length" class="alert-list">
            <li v-for="event in events" :key="event.id" class="alert-list__item">
              <div
                class="alert-item"
                :class="{ 'alert-item--active': isFocused(event) }"
                role="button"
                tabindex="0"
                @click="focusEvent(event)"
                @keydown.enter="focusEvent(event)"
              >
                <span class="alert-item__top">
                  <span class="alert-item__asset">{{ event.asset }}</span>
                  <span class="alert-chip" :class="`alert-chip--${event.level}`">
                    {{ LEVEL_LABEL[event.level] }}
                  </span>
                </span>
                <span class="alert-item__type">
                  滚动波动率
                  <template v-if="event.days > 1">连续 {{ event.days }} 个交易日</template>
                  高于历史 90% 分位
                </span>
                <span class="alert-item__meta">
                  {{ event.startDate }}<template v-if="event.days > 1"> ~ {{ event.endDate }}</template>
                  · 峰值 {{ (event.peakValue * 100).toFixed(1) }}%（阈值 {{ (event.threshold * 100).toFixed(1) }}%）
                </span>
                <button
                  type="button"
                  class="alert-item__toggle"
                  @click.stop="toggleEvent(event.id)"
                >
                  {{ isExpanded(event.id) ? '收起明细' : '展开明细' }}
                </button>
              </div>
              <ul v-if="isExpanded(event.id)" class="alert-detail">
                <li v-for="point in event.points" :key="point.date" class="alert-detail__row">
                  <span>{{ point.date }}</span>
                  <span>{{ (point.value * 100).toFixed(1) }}%</span>
                  <span class="alert-detail__ratio">×{{ point.ratio.toFixed(2) }}</span>
                </li>
              </ul>
            </li>
          </ul>
          <p v-else class="alert-panel__empty">
            近期没有资产突破历史波动率阈值，暂无异常。
          </p>
        </div>

        <div class="alert-panel__foot">
          <button type="button" class="link-button" :disabled="!events.length" @click="showAll = true">
            查看全部预警（{{ events.length }} 个持续事件）
          </button>
        </div>
      </aside>
    </div>

    <section class="compare">
      <div class="compare__head">
        <h3 class="section-title">核心资产风险对比</h3>
        <span class="data-hint">历史分位 · 点击切换</span>
      </div>

      <ul class="risk-bars">
        <li v-for="item in riskRanking" :key="item.name">
          <button
            type="button"
            class="risk-bar"
            :class="{ 'risk-bar--active': item.name === selectedName }"
            @click="selectAsset(item.name)"
          >
            <span class="risk-bar__name">{{ item.name }}</span>
            <span class="risk-bar__track">
              <span
                class="risk-bar__fill"
                :class="`risk-bar__fill--${item.percentile !== null && item.percentile >= 90 ? 'high' : item.percentile !== null && item.percentile >= 75 ? 'elevated' : 'watch'}`"
                :style="{ width: `${Math.min(100, Math.max(2, item.percentile ?? 0))}%` }"
              ></span>
            </span>
            <span class="risk-bar__value">
              {{ item.percentile === null ? '--' : `${item.percentile.toFixed(0)}%` }}
            </span>
            <span class="risk-bar__vol">{{ formatVol(item.currentVol) }}</span>
          </button>
        </li>
        <li v-if="!riskRanking.length" class="risk-bars__empty">暂无可用数据</li>
      </ul>
    </section>

    <el-dialog v-model="showAll" title="全部风险预警" width="760px" append-to-body>
      <p class="dialog-hint">
        同一资产连续交易日突破同一阈值已合并为持续事件；点击任一事件可定位左侧图表。
      </p>
      <ul class="dialog-list">
        <li v-for="event in events" :key="`dlg-${event.id}`">
          <button type="button" class="dialog-item" @click="focusFromDialog(event)">
            <span class="dialog-item__main">
              <span class="dialog-item__asset">{{ event.asset }}</span>
              <span class="dialog-item__meta">
                {{ event.startDate }}<template v-if="event.days > 1"> ~ {{ event.endDate }}</template>
                · 连续 {{ event.days }} 个交易日 · 峰值 {{ (event.peakValue * 100).toFixed(1) }}%
              </span>
            </span>
            <span class="alert-chip" :class="`alert-chip--${event.level}`">
              {{ LEVEL_LABEL[event.level] }}
            </span>
          </button>
        </li>
        <li v-if="!events.length" class="dialog-empty">暂无预警事件</li>
      </ul>
    </el-dialog>
  </div>
</template>

<style scoped>
.risk {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.risk__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.risk__legend {
  display: flex;
  gap: 8px;
}

.risk-chip {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: var(--fs-aux);
  font-weight: 600;
}

.risk-chip--watch {
  background: var(--gold-soft);
  color: var(--gold);
}

.risk-chip--elevated {
  background: var(--orange-soft);
  color: var(--orange);
}

.risk-chip--high {
  background: var(--up-soft);
  color: var(--up);
}

.risk__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border: 1px solid var(--up);
  border-radius: var(--radius-panel);
  background: var(--up-soft);
  font-size: var(--fs-small);
}

.risk__error p {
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

.link-button:hover {
  text-decoration: underline;
}

.link-button:disabled {
  color: var(--text-faint);
  cursor: default;
  text-decoration: none;
}

.risk__body {
  display: grid;
  grid-template-columns: minmax(0, 13fr) minmax(300px, 7fr);
  gap: 22px;
  align-items: stretch;
  height: clamp(600px, calc(100vh - 220px), 820px);
}

.vol-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  padding: 22px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.vol-panel__top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border);
}

.vol-panel__asset {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vol-panel__select {
  width: 240px;
}

.vol-panel__meta {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.vol-panel__metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.vol-panel__metric-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.vol-panel__metric-value {
  font-size: var(--fs-metric);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.vol-panel__metric-meta {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.vol-panel__side {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 170px;
}

.vol-panel__side-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.vol-panel__side-row b {
  font-size: var(--fs-small);
  color: var(--text-primary);
}

.vol-panel__chart {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  min-height: 0;
  padding-top: 8px;
}

.vol-panel__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 280px;
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.vol-chart {
  display: block;
  width: 100%;
  height: auto;
}

.vol-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.vol-chart__tick {
  fill: var(--chart-axis);
  font-size: 16px;
}

.vol-chart__reference {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 6 5;
}

.vol-chart__threshold {
  stroke: var(--orange);
  stroke-width: 1.4;
  stroke-dasharray: 4 4;
  stroke-opacity: 0.8;
}

.vol-chart__threshold-label {
  fill: var(--orange);
  font-size: 13px;
}

.vol-chart__line {
  fill: none;
  stroke: var(--accent);
  stroke-width: 2.2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.vol-chart__dot {
  fill: var(--up);
  fill-opacity: 0.85;
}

.vol-chart__focus {
  stroke: var(--select-border);
  stroke-width: 1.6;
  stroke-dasharray: 3 3;
}

.vol-chart__crosshair {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.vol-chart__hover-dot {
  fill: var(--accent);
  stroke: var(--bg-page);
  stroke-width: 2;
}

.vol-chart__tooltip {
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

.vol-chart__tooltip-date {
  color: var(--chart-tooltip-muted);
}

.vol-chart__tooltip-value {
  font-size: var(--fs-small);
  font-weight: 600;
}

.vol-chart__tooltip-flag {
  color: var(--orange);
}

.vol-panel__method {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.vol-panel__method summary {
  cursor: pointer;
  color: var(--text-secondary);
}

.vol-panel__method p {
  margin: 8px 0 0;
  line-height: 1.7;
}

.vol-panel__method strong {
  color: var(--text-primary);
  font-weight: 600;
}

.alert-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  padding: 20px 20px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.alert-panel__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}

.alert-panel__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.alert-panel__subtitle {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--text-muted);
}

.alert-panel__count {
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--select-bg);
  color: var(--select-text);
  font-size: var(--fs-aux);
  font-weight: 600;
  white-space: nowrap;
}

.alert-panel__scroll {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  margin-top: 12px;
  padding-right: 4px;
  overflow-y: auto;
}

.alert-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.alert-list__item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.alert-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.alert-item:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.alert-item--active {
  border-color: var(--select-border);
  background: var(--select-bg);
}

.alert-item__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.alert-item__asset {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text-primary);
}

.alert-item--active .alert-item__asset {
  color: var(--select-text);
}

.alert-chip {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.alert-chip--watch {
  background: var(--gold-soft);
  color: var(--gold);
}

.alert-chip--elevated {
  background: var(--orange-soft);
  color: var(--orange);
}

.alert-chip--high {
  background: var(--up-soft);
  color: var(--up);
}

.alert-item__type {
  font-size: var(--fs-small);
  color: var(--text-secondary);
}

.alert-item__meta {
  font-size: 13px;
  color: var(--text-muted);
}

.alert-item__toggle {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: 13px;
  cursor: pointer;
}

.alert-item__toggle:hover {
  text-decoration: underline;
}

.alert-detail {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: -2px 0 2px;
  padding: 8px 14px;
  border-left: 2px solid var(--select-border);
  background: var(--bg-panel-2);
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
  list-style: none;
  font-size: 13px;
  color: var(--text-secondary);
}

.alert-detail__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 12px;
  padding: 2px 0;
}

.alert-detail__ratio {
  color: var(--text-muted);
}

.alert-panel__empty {
  margin: 0;
  padding: 20px 0;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-muted);
}

.alert-panel__foot {
  padding-top: 10px;
  border-top: 1px solid var(--border);
}

.compare {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 22px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.compare__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px;
}

.risk-bars {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.risk-bar {
  display: grid;
  grid-template-columns: 180px minmax(0, 1fr) 56px 64px;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
  background: transparent;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.risk-bar:hover {
  background: var(--bg-hover);
}

.risk-bar--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  font-weight: 600;
}

.risk-bar__name {
  font-size: var(--fs-small);
  color: var(--text-primary);
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.risk-bar--active .risk-bar__name {
  color: var(--select-text);
}

.risk-bar__track {
  position: relative;
  display: block;
  height: 12px;
  border-radius: 6px;
  background: var(--bg-panel-2);
  overflow: hidden;
}

.risk-bar__fill {
  display: block;
  height: 100%;
  border-radius: 6px;
}

.risk-bar__fill--watch {
  background: var(--gold);
}

.risk-bar__fill--elevated {
  background: var(--orange);
}

.risk-bar__fill--high {
  background: var(--up);
}

.risk-bar__value {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
  text-align: right;
}

.risk-bar__vol {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  text-align: right;
}

.risk-bars__empty {
  padding: 16px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.dialog-hint {
  margin: 0 0 12px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.dialog-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 480px;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}

.dialog-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  text-align: left;
  cursor: pointer;
}

.dialog-item:hover {
  border-color: var(--select-border);
  background: var(--bg-hover);
}

.dialog-item__main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.dialog-item__asset {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.dialog-item__meta {
  font-size: 13px;
  color: var(--text-muted);
}

.dialog-empty {
  padding: 18px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

@media (max-width: 1180px) {
  .risk__body {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }

  .vol-panel {
    height: auto;
  }

  .alert-panel {
    height: auto;
    max-height: 640px;
  }
}

@media (max-width: 760px) {
  .risk-bar {
    grid-template-columns: 110px minmax(0, 1fr) 48px;
  }

  .risk-bar__vol {
    display: none;
  }

  .vol-panel__select {
    width: 100%;
  }
}
</style>
