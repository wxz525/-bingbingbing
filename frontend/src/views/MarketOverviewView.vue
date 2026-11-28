<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { getMarketRanking, getMarketSeries, listMarketAssets } from '@/api/market'
import { listNews } from '@/api/news'
import type { MarketAsset, MarketRankingItem, MarketSeries } from '@/types/market'
import type { NewsListItem } from '@/types/news'
import { isAbortError } from '@/utils/format'
import {
  alignReturns,
  annualizedVolatility,
  historicalPercentile,
  pairwiseCorrelations,
  periodStats,
  rollingVolatility,
  validPoints,
  type PairCorrelation,
  type Point,
} from '@/utils/marketOverview'

const emit = defineEmits<{
  (event: 'open-asset', name: string): void
  (event: 'open-section', section: 'monitor' | 'macro' | 'research' | 'portfolio'): void
  (event: 'open-risk'): void
  (event: 'open-correlation'): void
}>()

interface CoreAssetConfig {
  name: string
  role: string
}

const CORE_ASSETS: CoreAssetConfig[] = [
  { name: '沪深300', role: 'A 股核心' },
  { name: '标普500', role: '美股' },
  { name: 'COMEX黄金期货', role: '商品' },
  { name: '美元指数DXY', role: '美元' },
  { name: '美国10年期国债收益率', role: '利率' },
]

const STATE_ASSETS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']

const STATE_OPTIONS = [
  { name: '沪深300', label: '沪深300' },
  { name: '中证500', label: '中证500' },
  { name: '创业板指', label: '创业板指' },
  { name: '恒生指数', label: '恒生指数' },
  { name: '标普500', label: '标普500' },
  { name: '纳斯达克100', label: '纳斯达克100' },
]

type RangeKey = '1m' | '3m' | '1y' | '3y' | 'all'

const RANGE_OPTIONS: { key: RangeKey; label: string; days: number | null }[] = [
  { key: '1m', label: '近1月', days: 31 },
  { key: '3m', label: '近3月', days: 92 },
  { key: '1y', label: '近1年', days: 366 },
  { key: '3y', label: '近3年', days: 1096 },
  { key: 'all', label: '全部', days: null },
]

const assets = ref<MarketAsset[]>([])
const seriesMap = ref<Record<string, MarketSeries>>({})
const ranking = ref<MarketRankingItem[]>([])
const latestNews = ref<NewsListItem[]>([])
const stateAsset = ref('沪深300')
const stateRange = ref<RangeKey>('1y')

const loading = ref(true)
const errorMessage = ref('')
const newsLoading = ref(false)

let controller: AbortController | null = null

function seriesPoints(name: string): Point[] {
  return validPoints(seriesMap.value[name]?.points)
}

function sliceByDays(points: Point[], days: number): Point[] {
  const list = validPoints(points)
  if (!list.length) {
    return []
  }
  const lastDate = Date.parse(list[list.length - 1][0])
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const index = list.findIndex((point) => Date.parse(point[0]) >= cutoff)
  return index <= 0 ? list : list.slice(index)
}

function sliceByRange(points: Point[], days: number | null): Point[] {
  return days === null ? validPoints(points) : sliceByDays(points, days)
}

async function loadAll(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''

  try {
    const names = [...new Set([...CORE_ASSETS.map((item) => item.name), ...STATE_ASSETS])]
    const assetResponse = await listMarketAssets(signal)
    const seriesList = await Promise.all(
      names.map((name) => getMarketSeries(name, signal).catch(() => null)),
    )

    const map: Record<string, MarketSeries> = {}
    seriesList.forEach((item, index) => {
      if (item) {
        map[names[index]] = item
      }
    })
    if (!Object.keys(map).length) {
      throw new Error('核心资产序列暂不可用')
    }
    assets.value = assetResponse.items
    seriesMap.value = map
    loading.value = false

    void loadSecondary(signal)
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    loading.value = false
    errorMessage.value = error instanceof Error ? error.message : '市场总览数据加载失败'
  }
}

async function loadSecondary(signal: AbortSignal): Promise<void> {
  try {
    const response = await getMarketRanking(31, signal)
    ranking.value = response.items
  } catch (error) {
    if (!isAbortError(error)) {
      ranking.value = []
    }
  }

  newsLoading.value = true
  try {
    const response = await listNews({ pageSize: 4 }, signal)
    latestNews.value = response.items
  } catch (error) {
    if (!isAbortError(error)) {
      latestNews.value = []
    }
  } finally {
    newsLoading.value = false
  }
}

onMounted(loadAll)

onBeforeUnmount(() => {
  controller?.abort()
})

function formatNumber(value: number, digits = 2): string {
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPercent(value: number, digits = 2): string {
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

interface CoreAssetRow {
  name: string
  role: string
  field: string
  latestText: string
  changeText: string
  tone: 'up' | 'down' | 'flat' | 'neutral'
  arrow: string
  date: string
  spark: string
  sparkTone: 'up' | 'down'
}

function sparkPath(points: Point[]): string {
  const list = points.slice(-60)
  if (list.length < 2) {
    return ''
  }
  const values = list.map((point) => point[1])
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  return list
    .map((point, index) => {
      const x = (index / (list.length - 1)) * 100
      const y = 28 - ((point[1] - min) / span) * 26
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
}

const coreRows = computed<CoreAssetRow[]>(() =>
  CORE_ASSETS.map((config) => {
    const series = seriesMap.value[config.name]
    const points = seriesPoints(config.name)
    const recent = points.slice(-2)
    if (!series || recent.length < 2) {
      return {
        name: config.name,
        role: config.role,
        field: series?.field ?? 'close',
        latestText: '暂无数据',
        changeText: '--',
        tone: 'flat',
        arrow: '',
        date: series?.end_date ?? '',
        spark: '',
        sparkTone: 'up',
      }
    }
    const [prevPoint, lastPoint] = recent
    const isYield = series.field === 'yield'
    const delta = lastPoint[1] - prevPoint[1]
    const ratio = prevPoint[1] === 0 ? 0 : lastPoint[1] / prevPoint[1] - 1
    const direction = delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat'
    const justBefore = points[points.length - 61]
    return {
      name: config.name,
      role: config.role,
      field: series.field,
      latestText: isYield ? `${formatNumber(lastPoint[1])}%` : formatNumber(lastPoint[1]),
      changeText: isYield
        ? `${delta >= 0 ? '+' : ''}${(delta * 100).toFixed(1)} bp`
        : formatPercent(ratio, 2),
      tone: isYield ? 'neutral' : direction,
      arrow: delta > 0 ? '↑' : delta < 0 ? '↓' : '·',
      date: lastPoint[0],
      spark: sparkPath(points.slice(-61)),
      sparkTone: justBefore && justBefore[1] > lastPoint[1] ? 'down' : 'up',
    }
  }),
)

const latestDataDate = computed(() => {
  const dates = Object.values(seriesMap.value)
    .map((series) => series.end_date)
    .filter(Boolean)
    .sort()
  return dates.length ? dates[dates.length - 1] : ''
})

/* ---------- 市场状态：所选区间行情与派生特征 ---------- */

const rangeOption = computed(
  () => RANGE_OPTIONS.find((item) => item.key === stateRange.value) ?? RANGE_OPTIONS[2],
)

const stateAllPoints = computed(() => seriesPoints(stateAsset.value))
const statePoints = computed(() => sliceByRange(stateAllPoints.value, rangeOption.value.days))
const stateStats = computed(() => periodStats(statePoints.value))

/** 近三年 20 日滚动年化波动率样本，用于当前波动率的历史分位 */
const volHistory = computed(() =>
  rollingVolatility(sliceByRange(stateAllPoints.value, 1096), 20).map((point) => point[1]),
)

const currentVol = computed(() => {
  const series = rollingVolatility(stateAllPoints.value, 20)
  if (series.length) {
    return series[series.length - 1][1]
  }
  return annualizedVolatility(stateAllPoints.value)
})

const volPercentile = computed(() =>
  currentVol.value === null ? null : historicalPercentile(currentVol.value, volHistory.value),
)

const volMedian = computed(() => {
  const list = volHistory.value
  if (!list.length) {
    return null
  }
  const sorted = [...list].sort((a, b) => a - b)
  return sorted[Math.floor(sorted.length / 2)]
})

const stateHeadline = computed(() => {
  const stats = stateStats.value
  if (!stats || stats.changePct === null) {
    return '--'
  }
  return formatPercent(stats.changePct, 1)
})

const stateTrendLabel = computed(() => {
  const stats = stateStats.value
  if (!stats || stats.changePct === null) {
    return '样本不足'
  }
  const trend = stats.changePct >= 0 ? '区间上涨' : '区间下跌'
  if (currentVol.value === null || volMedian.value === null) {
    return trend
  }
  const vol = currentVol.value >= volMedian.value ? '波动偏高' : '波动偏低'
  return `${trend} · ${vol}`
})

const stateSentence = computed(() => {
  const stats = stateStats.value
  if (!stats || stats.changePct === null) {
    return '该资产在所选区间内的有效历史样本不足，暂无法派生区间涨跌与波动特征。'
  }
  const trend = stats.changePct >= 0 ? '上涨' : '下跌'
  const volText =
    currentVol.value === null
      ? '当前波动率样本不足'
      : `20 日年化波动率 ${(currentVol.value * 100).toFixed(1)}%`
  const percentileText =
    volPercentile.value === null ? '' : `，处于近三年 ${volPercentile.value.toFixed(0)}% 分位`
  return `${rangeOption.value.label}${trend} ${Math.abs(stats.changePct * 100).toFixed(1)}%，${volText}${percentileText}。`
})

/* ---------- 大型历史行情面积图 ---------- */

const CHART_W = 960
const CHART_H = 280
const CHART_PAD = { left: 66, right: 22, top: 14, bottom: 32 }
const chartPlotWidth = CHART_W - CHART_PAD.left - CHART_PAD.right
const chartPlotHeight = CHART_H - CHART_PAD.top - CHART_PAD.bottom

const priceChart = computed(() => {
  const points = statePoints.value
  if (points.length < 2) {
    return null
  }
  const values = points.map((point) => point[1])
  const rawMin = Math.min(...values)
  const rawMax = Math.max(...values)
  const span = rawMax - rawMin || Math.max(Math.abs(rawMax) * 0.01, 1)
  const min = rawMin - span * 0.08
  const max = rawMax + span * 0.08

  const xFor = (index: number) =>
    CHART_PAD.left + (index / (points.length - 1)) * chartPlotWidth
  const yFor = (value: number) =>
    CHART_PAD.top + (1 - (value - min) / (max - min)) * chartPlotHeight

  const line = points
    .map(
      (point, index) =>
        `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(point[1]).toFixed(1)}`,
    )
    .join(' ')
  const area = `${line} L${xFor(points.length - 1).toFixed(1)},${(
    CHART_PAD.top + chartPlotHeight
  ).toFixed(1)} L${xFor(0).toFixed(1)},${(CHART_PAD.top + chartPlotHeight).toFixed(1)} Z`

  const rising = points[points.length - 1][1] >= points[0][1]

  const yTicks = Array.from({ length: 4 }, (_, index) => {
    const value = min + ((max - min) * index) / 3
    return { value, y: yFor(value), text: formatNumber(value, value >= 1000 ? 0 : 2) }
  })

  const ratios = [0, 0.25, 0.5, 0.75, 1]
  const xTicks = ratios.map((ratio) => {
    const index = Math.round((points.length - 1) * ratio)
    return { index, x: xFor(index), text: points[index][0] }
  })

  return {
    points,
    xFor,
    yFor,
    line,
    area,
    rising,
    yTicks,
    xTicks,
    firstDate: points[0][0],
    lastDate: points[points.length - 1][0],
    lastValue: points[points.length - 1][1],
    startY: yFor(points[0][1]),
    endY: yFor(points[points.length - 1][1]),
  }
})

const hoverIndex = ref<number | null>(null)

function handleChartMove(event: MouseEvent): void {
  const target = event.currentTarget as SVGElement
  const rect = target.getBoundingClientRect()
  const points = statePoints.value
  if (!rect.width || points.length < 2) {
    return
  }
  const ratio = (event.clientX - rect.left) / rect.width
  const index = Math.round(
    ((ratio * CHART_W - CHART_PAD.left) / chartPlotWidth) * (points.length - 1),
  )
  hoverIndex.value = Math.min(Math.max(index, 0), points.length - 1)
}

function clearChartHover(): void {
  hoverIndex.value = null
}

const hoverPoint = computed(() => {
  const chart = priceChart.value
  const index = hoverIndex.value
  if (!chart || index === null || !chart.points[index]) {
    return null
  }
  const point = chart.points[index]
  const previous = index > 0 ? chart.points[index - 1][1] : null
  return {
    date: point[0],
    value: point[1],
    valueText: formatNumber(point[1]),
    changeText:
      previous === null || previous === 0
        ? '--'
        : formatPercent(point[1] / previous - 1, 2),
    changeTone:
      previous === null ? 'flat' : point[1] > previous ? 'up' : point[1] < previous ? 'down' : 'flat',
    x: chart.xFor(index),
    y: chart.yFor(point[1]),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(point[1]) / CHART_H) * 100,
  }
})

function setStateAsset(name: string): void {
  stateAsset.value = name
  hoverIndex.value = null
}

function setRange(key: RangeKey): void {
  stateRange.value = key
  hoverIndex.value = null
}

/* ---------- 重点信号 ---------- */

interface SignalCard {
  key: 'risk' | 'correlation' | 'macro'
  title: string
  headline: string
  detail: string
  action: string
  tone: 'orange' | 'purple' | 'teal'
}

const riskSignal = computed<{ name: string; percentile: number } | null>(() => {
  let best: { name: string; percentile: number } | null = null
  for (const name of Object.keys(seriesMap.value)) {
    const points = seriesPoints(name)
    if (points.length < 80) {
      continue
    }
    const recent = points.slice(-21)
    const currentVolatility = annualizedVolatility(recent)
    if (currentVolatility === null) {
      continue
    }
    const history: number[] = []
    const windowPoints = points.slice(-756)
    for (let end = 21; end < windowPoints.length; end += 5) {
      const vol = annualizedVolatility(windowPoints.slice(end - 21, end + 1))
      if (vol !== null) {
        history.push(vol)
      }
    }
    if (history.length < 20) {
      continue
    }
    const below = history.filter((item) => item <= currentVolatility).length
    const percentile = (below / history.length) * 100
    if (!best || percentile > best.percentile) {
      best = { name, percentile }
    }
  }
  return best
})

const correlationSignal = computed<{ pair: PairCorrelation; sampleCount: number } | null>(() => {
  const names = STATE_ASSETS.filter((name) => seriesPoints(name).length > 60)
  if (names.length < 2) {
    return null
  }
  const aligned = alignReturns(
    names.map((name) => ({ name, points: sliceByDays(seriesPoints(name), 366) })),
    40,
  )
  if (!aligned) {
    return null
  }
  const pairs = pairwiseCorrelations(aligned)
  if (!pairs.length) {
    return null
  }
  return { pair: pairs[0], sampleCount: aligned.returns[pairs[0].a]?.length ?? 0 }
})

const macroSignal = computed(() => (latestNews.value.length ? latestNews.value[0] : null))

const signals = computed<SignalCard[]>(() => {
  const cards: SignalCard[] = []
  const risk = riskSignal.value
  cards.push({
    key: 'risk',
    title: '风险监测',
    headline: risk
      ? `${risk.name} 波动率处于历史 ${risk.percentile.toFixed(0)}% 分位`
      : '暂无可用信号',
    detail: risk
      ? risk.percentile >= 75
        ? '近期波动高于近三年多数时段，建议查看滚动波动率与回撤。'
        : '核心资产波动整体处于历史常态区间，暂无显著异常。'
      : '历史样本不足，暂无法计算滚动波动率分位。',
    action: '查看风险监测',
    tone: 'orange',
  })

  const corr = correlationSignal.value
  cards.push({
    key: 'correlation',
    title: '资产关联',
    headline: corr
      ? `${corr.pair.a} × ${corr.pair.b} ${corr.pair.value.toFixed(2)}`
      : '暂无可用信号',
    detail: corr
      ? `近一年日收益率相关系数，为所选核心资产中${corr.pair.value >= 0 ? '正' : '负'}相关最强的一对（样本 ${corr.sampleCount} 个交易日）。`
      : '共同交易日样本不足，暂无法计算相关性。',
    action: '查看关联研究',
    tone: 'purple',
  })

  const macro = macroSignal.value
  cards.push({
    key: 'macro',
    title: '宏观事件',
    headline: macro ? macro.title : '暂无可用信号',
    detail: macro
      ? `${macro.date ?? '日期未知'} · ${macro.source ?? '来源未知'}。当前仅有财经资讯，结构化经济日历尚未接入。`
      : '资讯库暂无内容，经济日历与宏观数据库尚未接入。',
    action: '查看宏观与事件',
    tone: 'teal',
  })

  return cards
})

function onSignal(card: SignalCard): void {
  if (card.key === 'risk') {
    emit('open-risk')
    return
  }
  if (card.key === 'correlation') {
    emit('open-correlation')
    return
  }
  emit('open-section', 'macro')
}

const outperformers = computed(() =>
  [...ranking.value].sort((a, b) => b.return_rate - a.return_rate).slice(0, 5),
)
const underperformers = computed(() =>
  [...ranking.value].sort((a, b) => a.return_rate - b.return_rate).slice(0, 5),
)

function rankingChange(item: MarketRankingItem): string {
  return `${item.return_rate >= 0 ? '+' : ''}${(item.return_rate * 100).toFixed(2)}%`
}

function toneClass(value: number): string {
  return value > 0 ? 'is-up' : value < 0 ? 'is-down' : 'is-flat'
}
</script>

<template>
  <div class="overview">
    <header class="overview__hero">
      <div>
        <p class="eyebrow">SYNAPSE 市场联觉 · Market Overview</p>
        <h1 class="overview__title">市场总览</h1>
        <p class="overview__lede">
          先理解市场所处位置，再深入研究资产之间的联系。
          <span v-if="latestDataDate">数据截止 {{ latestDataDate }}。</span>
        </p>
      </div>
      <div class="overview__status">
        <span class="overview__status-label">数据范围</span>
        <span class="overview__status-value">{{ assets.length }} 项资产 · 日频</span>
        <span class="overview__status-note">来源：本地行情库，非实时行情</span>
      </div>
    </header>

    <div v-if="errorMessage" class="overview__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="loadAll">重新加载</button>
    </div>

    <div class="overview__top">
      <section class="state-panel">
        <div class="state-panel__head">
          <p class="eyebrow">Market State</p>
          <button type="button" class="state-panel__cta" @click="emit('open-asset', stateAsset)">
            进入市场监控 →
          </button>
        </div>

        <div class="state-panel__switch">
          <button
            v-for="option in STATE_OPTIONS"
            :key="option.name"
            type="button"
            class="state-chip"
            :class="{ 'state-chip--active': stateAsset === option.name }"
            @click="setStateAsset(option.name)"
          >
            {{ option.label }}
          </button>
        </div>

        <div class="state-panel__headline">
          <span
            class="state-panel__metric"
            :class="(stateStats?.changePct ?? 0) >= 0 ? 'is-up' : 'is-down'"
          >
            {{ stateHeadline }}
          </span>
          <span class="state-panel__metric-caption">{{ rangeOption.label }}区间涨跌幅</span>
          <span class="state-panel__trend">{{ stateTrendLabel }}</span>
        </div>
        <p class="state-panel__sentence">{{ stateSentence }}</p>

        <div class="state-panel__chart-head">
          <div class="state-panel__ranges" role="group" aria-label="时间区间">
            <button
              v-for="option in RANGE_OPTIONS"
              :key="option.key"
              type="button"
              class="range-button"
              :class="{ 'range-button--active': stateRange === option.key }"
              @click="setRange(option.key)"
            >
              {{ option.label }}
            </button>
          </div>
          <span class="data-hint">单位：指数点位 · 颜色 = 区间涨跌</span>
        </div>

        <div class="state-panel__chart">
          <div v-if="loading" class="state-panel__placeholder">行情序列加载中</div>
          <div v-else-if="!priceChart" class="state-panel__placeholder">
            该资产在所选区间内的历史样本不足，暂无法绘制行情图
          </div>
          <template v-else>
            <svg
              :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
              class="state-chart"
              role="img"
              :aria-label="`${stateAsset} ${rangeOption.label}价格走势`"
              @mousemove="handleChartMove"
              @mouseleave="clearChartHover"
            >
              <line
                v-for="(tick, index) in priceChart.yTicks"
                :key="`gy-${index}`"
                :x1="CHART_PAD.left"
                :x2="CHART_W - CHART_PAD.right"
                :y1="tick.y"
                :y2="tick.y"
                class="state-chart__grid"
              />
              <text
                v-for="(tick, index) in priceChart.yTicks"
                :key="`ty-${index}`"
                :x="CHART_PAD.left - 10"
                :y="tick.y + 4"
                class="state-chart__tick"
                text-anchor="end"
              >
                {{ tick.text }}
              </text>
              <text
                v-for="(tick, index) in priceChart.xTicks"
                :key="`tx-${index}`"
                :x="tick.x"
                :y="CHART_H - 12"
                class="state-chart__tick"
                :text-anchor="index === 0 ? 'start' : index === priceChart.xTicks.length - 1 ? 'end' : 'middle'"
              >
                {{ tick.text }}
              </text>

              <path
                :d="priceChart.area"
                class="state-chart__area"
                :class="priceChart.rising ? 'state-chart__area--up' : 'state-chart__area--down'"
              />
              <path
                :d="priceChart.line"
                class="state-chart__line"
                :class="priceChart.rising ? 'state-chart__line--up' : 'state-chart__line--down'"
              />

              <line
                v-if="hoverPoint"
                :x1="hoverPoint.x"
                :x2="hoverPoint.x"
                :y1="CHART_PAD.top"
                :y2="CHART_H - CHART_PAD.bottom"
                class="state-chart__crosshair"
              />
              <circle
                v-if="hoverPoint"
                :cx="hoverPoint.x"
                :cy="hoverPoint.y"
                r="4.5"
                class="state-chart__hover-dot"
                :class="priceChart.rising ? 'state-chart__hover-dot--up' : 'state-chart__hover-dot--down'"
              />
            </svg>

            <div
              v-if="hoverPoint"
              class="state-chart__tooltip"
              :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }"
            >
              <span class="state-chart__tooltip-date">{{ hoverPoint.date }}</span>
              <span class="state-chart__tooltip-value">{{ hoverPoint.valueText }}</span>
              <span class="state-chart__tooltip-change" :class="`is-${hoverPoint.changeTone}`">
                单日 {{ hoverPoint.changeText }}
              </span>
            </div>
          </template>
        </div>

        <div class="state-panel__foot">
          <span class="data-hint">
            <template v-if="priceChart && priceChart.points.length">
              {{ priceChart.firstDate }} ~ {{ priceChart.lastDate }} · {{ priceChart.points.length }} 个交易日
            </template>
            <template v-else>{{ stateStats ? `${stateStats.firstDate} ~ ${stateStats.lastDate}` : '--' }}</template>
            · 基于历史行情特征，非正式市场状态模型
          </span>
        </div>
      </section>

      <section class="core-panel">
        <div class="core-panel__head">
          <div>
            <p class="eyebrow">Global Core Assets</p>
            <h2 class="section-title">全球核心资产</h2>
          </div>
        </div>

        <div v-if="loading" class="core-panel__loading">核心资产加载中</div>
        <ul v-else class="core-list">
          <li v-for="row in coreRows" :key="row.name" class="core-list__item">
            <button type="button" class="core-row" @click="emit('open-asset', row.name)">
              <span class="core-row__main">
                <span class="core-row__name">{{ row.name }}</span>
                <span class="core-row__role">{{ row.role }} · {{ row.date }}</span>
              </span>
              <svg
                v-if="row.spark"
                viewBox="0 0 100 30"
                preserveAspectRatio="none"
                class="core-row__spark"
                :aria-label="`${row.name} 近 60 个交易日走势`"
              >
                <path
                  :d="row.spark"
                  class="core-row__spark-line"
                  :class="row.sparkTone === 'up' ? 'core-row__spark-line--up' : 'core-row__spark-line--down'"
                />
              </svg>
              <span class="core-row__numbers">
                <span class="core-row__value">{{ row.latestText }}</span>
                <span class="core-row__change" :class="`is-${row.tone}`">
                  <span v-if="row.arrow" class="core-row__arrow">{{ row.arrow }}</span>{{ row.changeText }}
                </span>
              </span>
            </button>
          </li>
        </ul>

        <p class="core-panel__note">
          微型走势 = 近 60 日方向；右侧 = 最新交易日变化；收益率用 % 与 bp。
        </p>
      </section>
    </div>

    <section class="signals">
      <div class="signals__head">
        <div>
          <p class="eyebrow">Key Signals</p>
          <h2 class="section-title">重点市场信号</h2>
        </div>
        <span class="data-hint">基于现有历史行情的派生结果，非实时预警</span>
      </div>

      <div class="signals__grid">
        <button
          v-for="card in signals"
          :key="card.key"
          type="button"
          class="signal-card"
          :class="`signal-card--${card.tone}`"
          @click="onSignal(card)"
        >
          <span class="signal-card__title">{{ card.title }}</span>
          <span class="signal-card__headline">{{ card.headline }}</span>
          <span class="signal-card__detail">{{ card.detail }}</span>
          <span class="signal-card__action">{{ card.action }} →</span>
        </button>
      </div>
    </section>

    <section class="more">
      <div class="more__head">
        <div>
          <p class="eyebrow">Market Performance</p>
          <h2 class="section-title">多资产区间表现</h2>
        </div>
        <span class="data-hint">近 1 个月 · 价格类资产区间涨跌</span>
      </div>

      <div class="more__grid">
        <div class="rank-panel">
          <h3 class="rank-panel__title">区间领涨</h3>
          <ul class="rank-list">
            <li v-for="item in outperformers" :key="item.name" class="rank-list__row">
              <button type="button" class="rank-list__name" @click="emit('open-asset', item.name)">
                {{ item.name }}
              </button>
              <span class="rank-list__category">{{ item.category }}</span>
              <span class="rank-list__value" :class="toneClass(item.return_rate)">
                {{ rankingChange(item) }}
              </span>
            </li>
            <li v-if="!outperformers.length" class="rank-list__empty">暂无排行数据</li>
          </ul>
        </div>

        <div class="rank-panel">
          <h3 class="rank-panel__title">区间领跌</h3>
          <ul class="rank-list">
            <li v-for="item in underperformers" :key="item.name" class="rank-list__row">
              <button type="button" class="rank-list__name" @click="emit('open-asset', item.name)">
                {{ item.name }}
              </button>
              <span class="rank-list__category">{{ item.category }}</span>
              <span class="rank-list__value" :class="toneClass(item.return_rate)">
                {{ rankingChange(item) }}
              </span>
            </li>
            <li v-if="!underperformers.length" class="rank-list__empty">暂无排行数据</li>
          </ul>
        </div>

        <div class="news-panel">
          <h3 class="rank-panel__title">最新财经资讯</h3>
          <div v-if="newsLoading" class="rank-list__empty">资讯加载中</div>
          <ul v-else class="news-list">
            <li v-for="item in latestNews" :key="item.id" class="news-list__row">
              <span class="news-list__date">{{ item.date ?? '--' }}</span>
              <span class="news-list__title">{{ item.title }}</span>
            </li>
            <li v-if="!latestNews.length" class="rank-list__empty">资讯库暂无内容</li>
          </ul>
          <button type="button" class="link-button" @click="emit('open-section', 'macro')">
            进入宏观与事件 →
          </button>
        </div>
      </div>
    </section>

    <section class="research-entry">
      <div class="research-entry__text">
        <p class="eyebrow">Deep Research</p>
        <h2 class="section-title">深度研究入口</h2>
        <p class="section-subtitle">
          费率、比值、利差与多资产对比均基于统一的历史样本口径，可在关联研究中继续探索。
        </p>
      </div>
      <div class="research-entry__actions">
        <button type="button" class="research-link" @click="emit('open-correlation')">
          <span class="research-link__title">相关性矩阵</span>
          <span class="research-link__hint">核心资产日收益率相关性</span>
        </button>
        <button type="button" class="research-link" @click="emit('open-section', 'research')">
          <span class="research-link__title">比值与利差</span>
          <span class="research-link__hint">商品比值 · 风格比值 · 期限利差</span>
        </button>
        <button type="button" class="research-link" @click="emit('open-section', 'portfolio')">
          <span class="research-link__title">投资组合</span>
          <span class="research-link__hint">固定权重 · 日度再平衡历史模拟</span>
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.overview {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.overview .eyebrow {
  margin: 0;
}

.overview .section-title {
  line-height: 1.25;
}

.overview__hero {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px 20px;
}

.overview__title {
  margin: 3px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.overview__lede {
  margin: 6px 0 0;
  max-width: 640px;
  font-size: var(--fs-body);
  color: var(--text-secondary);
}

.overview__status {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-left: 18px;
  border-left: 1px solid var(--border);
  text-align: right;
}

.overview__status-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.overview__status-value {
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.overview__status-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.overview__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border: 1px solid var(--up);
  border-radius: var(--radius-panel);
  background: var(--up-soft);
  color: var(--text-primary);
  font-size: var(--fs-small);
}

.overview__error p {
  margin: 0;
}

.link-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.link-button:hover {
  text-decoration: underline;
}

.overview__top {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(310px, 2fr);
  gap: 24px;
  align-items: stretch;
}

.state-panel {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-height: 0;
  padding: 14px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.state-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.state-panel__switch {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.state-chip {
  padding: 4px 11px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}

.state-chip:hover {
  color: var(--text-primary);
  border-color: var(--border-strong);
}

.state-chip--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.state-panel__trend {
  padding: 4px 11px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-size: var(--fs-aux);
  white-space: nowrap;
}

.state-panel__headline {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 12px;
}

.state-panel__metric {
  font-size: var(--fs-hero);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.05;
}

.state-panel__metric-caption {
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.state-panel__sentence {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-secondary);
}

.state-panel__chart-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 14px;
  margin-top: 2px;
}

.state-panel__ranges {
  display: inline-flex;
}

.range-button {
  padding: 4px 11px;
  border: 1px solid var(--border);
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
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

.state-panel__chart {
  position: relative;
  flex: 0 0 auto;
  aspect-ratio: 960 / 250;
  min-height: 0;
  margin-top: 2px;
}

.state-panel__placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 210px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-control);
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.state-chart {
  display: block;
  width: 100%;
  height: 100%;
  max-height: none;
}

.state-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.state-chart__tick {
  fill: var(--chart-axis);
  font-size: 17px;
}

.state-chart__area--up {
  fill: var(--up-soft);
}

.state-chart__area--down {
  fill: var(--down-soft);
}

.state-chart__line {
  fill: none;
  stroke-width: 2.4;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.state-chart__line--up {
  stroke: var(--up);
}

.state-chart__line--down {
  stroke: var(--down);
}

.state-chart__crosshair {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.state-chart__hover-dot {
  stroke: var(--bg-panel);
  stroke-width: 2;
}

.state-chart__hover-dot--up {
  fill: var(--up);
}

.state-chart__hover-dot--down {
  fill: var(--down);
}

.state-chart__tooltip {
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

.state-chart__tooltip-date {
  color: var(--chart-tooltip-muted);
}

.state-chart__tooltip-value {
  font-size: var(--fs-small);
  font-weight: 600;
}

.state-chart__tooltip-change {
  font-size: 12px;
}

.state-chart__tooltip-change.is-up {
  color: var(--up);
}

.state-chart__tooltip-change.is-down {
  color: var(--down);
}

.state-chart__tooltip-change.is-flat {
  color: var(--chart-tooltip-muted);
}

.state-panel__foot {
  padding-top: 4px;
  border-top: 1px solid var(--border);
}

.state-panel__cta {
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
  white-space: nowrap;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}

.state-panel__cta:hover {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
}

.core-panel {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.core-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 4px 8px;
}

.core-panel__loading {
  padding: 24px 0;
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.core-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  justify-content: space-between;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.core-list__item {
  display: flex;
}

.core-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 84px auto;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 3px 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.core-row:hover {
  background: var(--bg-hover);
}

.core-row__main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.core-row__name {
  font-size: var(--fs-body);
  font-weight: 600;
  line-height: 1.3;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.core-row__role {
  font-size: var(--fs-aux);
  line-height: 1.35;
  color: var(--text-muted);
}

.core-row__spark {
  width: 84px;
  height: 28px;
}

.core-row__spark-line {
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
}

.core-row__spark-line--up {
  stroke: var(--up);
}

.core-row__spark-line--down {
  stroke: var(--down);
}

.core-row__numbers {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 0;
  min-width: 92px;
}

.core-row__value {
  font-size: var(--fs-h2);
  font-weight: 600;
  line-height: 1.2;
  color: var(--text-primary);
}

.core-row__change {
  font-size: var(--fs-small);
  font-weight: 600;
  line-height: 1.3;
}

.core-row__change.is-neutral {
  color: var(--neutral);
}

.core-row__arrow {
  margin-right: 2px;
}

.core-panel__note {
  margin: 0;
  padding-top: 6px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.45;
  color: var(--text-muted);
}

.signals {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.signals__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px;
}

.signals__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

.signal-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-top: 3px solid var(--signal-color);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, transform 0.15s ease;
}

.signal-card:hover {
  background: var(--bg-hover);
}

.signal-card:focus-visible {
  outline: 2px dashed var(--focus-ring);
  outline-offset: 2px;
}

.signal-card--orange {
  --signal-color: var(--orange);
}

.signal-card--purple {
  --signal-color: var(--purple);
}

.signal-card--teal {
  --signal-color: var(--teal);
}

.signal-card__title {
  font-size: var(--fs-aux);
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--signal-color);
}

.signal-card__headline {
  font-size: var(--fs-h2);
  font-weight: 600;
  line-height: 1.35;
  color: var(--text-primary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.signal-card__detail {
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-secondary);
}

.signal-card__action {
  margin-top: 4px;
  font-size: var(--fs-aux);
  font-weight: 600;
  color: var(--signal-color);
}

.more {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.more__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px;
}

.more__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(0, 1.2fr);
  gap: 20px;
}

.rank-panel,
.news-panel {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.rank-panel__title {
  margin: 0 0 12px;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.rank-list,
.news-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.rank-list__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  padding: 9px 0;
  border-bottom: 1px solid var(--border);
}

.rank-list__row:last-child {
  border-bottom: 0;
}

.rank-list__name {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: var(--fs-small);
  text-align: left;
  cursor: pointer;
}

.rank-list__name:hover {
  color: var(--accent);
}

.rank-list__category {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.rank-list__value {
  font-size: var(--fs-small);
  font-weight: 600;
}

.rank-list__empty {
  padding: 12px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.news-list__row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 0;
  border-bottom: 1px solid var(--border);
}

.news-list__row:last-child {
  border-bottom: 0;
}

.news-list__date {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.news-list__title {
  font-size: var(--fs-small);
  line-height: 1.5;
  color: var(--text-primary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.news-panel .link-button {
  margin-top: 12px;
}

.research-entry {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 24px 26px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
}

.research-entry__text {
  max-width: 520px;
}

.research-entry__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.research-link {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.research-link:hover {
  border-color: var(--select-border);
  background: var(--bg-hover);
}

.research-link__title {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.research-link__hint {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

@media (max-width: 1439px) {
  .state-panel__chart {
    aspect-ratio: 960 / 190;
  }

  .signals__head > div {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 10px;
  }
}

@media (max-width: 1180px) {
  .overview__top {
    grid-template-columns: minmax(0, 1fr);
  }

  .state-panel {
    min-height: 0;
  }

  .signals__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .more__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .news-panel {
    grid-column: 1 / -1;
  }
}

@media (max-width: 760px) {
  .signals__grid,
  .more__grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .state-panel,
  .core-panel {
    padding: 18px;
  }

  .core-row {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .core-row__spark {
    display: none;
  }
}
</style>
