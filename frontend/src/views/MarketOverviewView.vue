<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { getMarketRanking, getMarketSeries, listMarketAssets } from '@/api/market'
import { listNews } from '@/api/news'
import type { MarketAsset, MarketRankingItem, MarketSeries } from '@/types/market'
import type { NewsListItem } from '@/types/news'
import { isAbortError } from '@/utils/format'
import {
  annualizedVolatility,
  alignReturns,
  maxDrawdown,
  pairwiseCorrelations,
  periodStats,
  rollingStateSamples,
  validPoints,
  type PairCorrelation,
  type Point,
  type StateSample,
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

const assets = ref<MarketAsset[]>([])
const seriesMap = ref<Record<string, MarketSeries>>({})
const ranking = ref<MarketRankingItem[]>([])
const latestNews = ref<NewsListItem[]>([])
const stateAsset = ref('沪深300')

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

/** 最近一年交易日窗口 */
function yearSlice(points: Point[]): Point[] {
  const oneYear = sliceByDays(points, 366)
  return oneYear.length > 30 ? oneYear : points.slice(-250)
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

interface StateMetrics {
  changePct: number | null
  volatility: number | null
  volPercentile: number | null
  samples: StateSample[]
  current: StateSample | null
  medianVol: number | null
  drawdown: number | null
  rangeLabel: string
  count: number
}

const stateMetrics = computed<StateMetrics>(() => {
  const points = seriesPoints(stateAsset.value)
  const year = yearSlice(points)
  const stats = periodStats(year)
  const volatility = annualizedVolatility(year)
  const samples = rollingStateSamples(year, 40, 4)
  const current: StateSample | null =
    samples.length > 0
      ? samples[samples.length - 1]
      : stats && volatility !== null && stats.changePct !== null
        ? { date: stats.lastDate, changePct: stats.changePct, volatility }
        : null

  const history = rollingStateSamples(sliceByDays(points, 1096), 40, 4)
  let volPercentile: number | null = null
  if (current && history.length >= 20) {
    const below = history.filter((item) => item.volatility <= current.volatility).length
    volPercentile = (below / history.length) * 100
  }
  const sorted = samples.map((item) => item.volatility).sort((a, b) => a - b)
  const medianVol = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null
  const drawdown = maxDrawdown(year)

  return {
    changePct: stats?.changePct ?? null,
    volatility,
    volPercentile,
    samples,
    current,
    medianVol,
    drawdown: drawdown?.value ?? null,
    rangeLabel: year.length ? `${year[0][0]} ~ ${year[year.length - 1][0]}` : '',
    count: year.length,
  }
})

const quadrantLabel = computed(() => {
  const metrics = stateMetrics.value
  if (metrics.changePct === null || metrics.volatility === null || metrics.medianVol === null) {
    return ''
  }
  const trend = metrics.changePct >= 0 ? '区间上涨' : '区间下跌'
  const vol = metrics.volatility >= metrics.medianVol ? '波动偏高' : '波动偏低'
  return `${trend} · ${vol}`
})

const stateHeadline = computed(() => {
  const metrics = stateMetrics.value
  if (metrics.changePct === null) {
    return '暂无数据'
  }
  return `${metrics.changePct >= 0 ? '+' : ''}${(metrics.changePct * 100).toFixed(1)}%`
})

const stateSentence = computed(() => {
  const metrics = stateMetrics.value
  if (metrics.changePct === null || metrics.volatility === null) {
    return '该资产的近一年历史样本不足，暂无法派生趋势与波动特征。'
  }
  const volText = `年化波动率 ${(metrics.volatility * 100).toFixed(1)}%`
  const percentileText =
    metrics.volPercentile === null
      ? '历史分位样本不足'
      : `处于近三年 ${metrics.volPercentile.toFixed(0)}% 分位`
  return `近一年区间涨跌 ${(metrics.changePct * 100).toFixed(1)}%，${volText}，${percentileText}。`
})

interface QuadrantPoint {
  x: number
  y: number
  sample: StateSample
}

const QUAD_WIDTH = 720
const QUAD_HEIGHT = 400
const QUAD_PAD = { left: 58, right: 24, top: 28, bottom: 44 }

const quadrant = computed(() => {
  const samples = stateMetrics.value.samples
  if (samples.length < 3) {
    return null
  }
  const changes = samples.map((item) => item.changePct)
  const vols = samples.map((item) => item.volatility)
  const xMin = Math.min(...changes, 0)
  const xMax = Math.max(...changes, 0)
  const yMin = Math.min(...vols)
  const yMax = Math.max(...vols)
  const xSpan = xMax - xMin || 0.01
  const ySpan = yMax - yMin || 0.005
  const plotWidth = QUAD_WIDTH - QUAD_PAD.left - QUAD_PAD.right
  const plotHeight = QUAD_HEIGHT - QUAD_PAD.top - QUAD_PAD.bottom

  const xFor = (value: number) => QUAD_PAD.left + ((value - xMin + xSpan * 0.06) / (xSpan * 1.12)) * plotWidth
  const yFor = (value: number) => QUAD_PAD.top + (1 - (value - yMin + ySpan * 0.08) / (ySpan * 1.16)) * plotHeight

  const points: QuadrantPoint[] = samples.map((sample) => ({
    x: xFor(sample.changePct),
    y: yFor(sample.volatility),
    sample,
  }))
  const path = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)},${point.y.toFixed(1)}`)
    .join(' ')
  const latest = points[points.length - 1]
  const medianVol = stateMetrics.value.medianVol ?? 0
  return {
    path,
    latest,
    samples: points,
    zeroX: xFor(0),
    medianY: yFor(medianVol),
    top: QUAD_PAD.top,
    bottom: QUAD_HEIGHT - QUAD_PAD.bottom,
    left: QUAD_PAD.left,
    right: QUAD_WIDTH - QUAD_PAD.right,
    xTickLabels: [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
      const value = xMin + (xMax - xMin) * ratio
      return { x: xFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
    yTickLabels: [0, 0.5, 1].map((ratio) => {
      const value = yMin + (yMax - yMin) * ratio
      return { y: yFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
  }
})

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
    const currentVol = annualizedVolatility(recent)
    if (currentVol === null) {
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
    const below = history.filter((item) => item <= currentVol).length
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
          <div>
            <p class="eyebrow">Market State</p>
            <div class="state-panel__switch">
              <button
                v-for="option in STATE_OPTIONS"
                :key="option.name"
                type="button"
                class="state-chip"
                :class="{ 'state-chip--active': stateAsset === option.name }"
                @click="stateAsset = option.name"
              >
                {{ option.label }}
              </button>
            </div>
          </div>
          <span class="state-panel__quadrant">{{ quadrantLabel }}</span>
        </div>

        <div class="state-panel__headline">
          <span class="state-panel__metric" :class="(stateMetrics.changePct ?? 0) >= 0 ? 'is-up' : 'is-down'">
            {{ stateHeadline }}
          </span>
          <span class="state-panel__metric-caption">近一年区间涨跌</span>
        </div>
        <p class="state-panel__sentence">{{ stateSentence }}</p>

        <div class="state-panel__chart">
          <div v-if="loading" class="state-panel__placeholder">行情序列加载中</div>
          <div v-else-if="!quadrant" class="state-panel__placeholder">
            该资产历史样本不足，暂无法绘制状态象限
          </div>
          <svg v-else :viewBox="`0 0 ${QUAD_WIDTH} ${QUAD_HEIGHT}`" class="quadrant" role="img" aria-label="趋势与波动象限">
            <rect x="0" y="0" width="100%" height="100%" class="quadrant__bg" />
            <rect
              :x="quadrant.zeroX"
              :y="quadrant.top"
              :width="quadrant.right - quadrant.zeroX"
              :height="quadrant.medianY - quadrant.top"
              class="quadrant__zone quadrant__zone--up-high"
            />
            <rect
              :x="quadrant.left"
              :y="quadrant.top"
              :width="quadrant.zeroX - quadrant.left"
              :height="quadrant.medianY - quadrant.top"
              class="quadrant__zone quadrant__zone--down-high"
            />
            <rect
              :x="quadrant.zeroX"
              :y="quadrant.medianY"
              :width="quadrant.right - quadrant.zeroX"
              :height="quadrant.bottom - quadrant.medianY"
              class="quadrant__zone quadrant__zone--up-low"
            />
            <rect
              :x="quadrant.left"
              :y="quadrant.medianY"
              :width="quadrant.zeroX - quadrant.left"
              :height="quadrant.bottom - quadrant.medianY"
              class="quadrant__zone quadrant__zone--down-low"
            />

            <line :x1="quadrant.zeroX" :x2="quadrant.zeroX" :y1="quadrant.top" :y2="quadrant.bottom" class="quadrant__axis" />
            <line :x1="quadrant.left" :x2="quadrant.right" :y1="quadrant.medianY" :y2="quadrant.medianY" class="quadrant__axis quadrant__axis--dashed" />

            <text :x="quadrant.right - 8" :y="quadrant.top + 18" class="quadrant__zone-label" text-anchor="end">上涨 · 高波动</text>
            <text :x="quadrant.right - 8" :y="quadrant.bottom - 8" class="quadrant__zone-label" text-anchor="end">上涨 · 低波动</text>
            <text :x="quadrant.left + 8" :y="quadrant.top + 18" class="quadrant__zone-label">下跌 · 高波动</text>
            <text :x="quadrant.left + 8" :y="quadrant.bottom - 8" class="quadrant__zone-label">下跌 · 低波动</text>

            <path :d="quadrant.path" class="quadrant__path" />
            <circle
              v-for="(point, index) in quadrant.samples ?? []"
              :key="`p-${index}`"
              :cx="point.x"
              :cy="point.y"
              r="2.4"
              class="quadrant__dot"
            />
            <circle :cx="quadrant.latest.x" :cy="quadrant.latest.y" r="6" class="quadrant__current" />
            <text
              :x="quadrant.latest.x"
              :y="quadrant.latest.y - 12"
              class="quadrant__current-label"
              text-anchor="middle"
            >
              当前
            </text>

            <line :x1="quadrant.left" :x2="quadrant.right" :y1="quadrant.bottom" :y2="quadrant.bottom" class="quadrant__base" />
            <line :x1="quadrant.left" :x2="quadrant.left" :y1="quadrant.top" :y2="quadrant.bottom" class="quadrant__base" />

            <text
              v-for="(tick, index) in quadrant.xTickLabels"
              :key="`x-${index}`"
              :x="tick.x"
              :y="quadrant.bottom + 22"
              class="quadrant__tick"
              text-anchor="middle"
            >
              {{ tick.text }}
            </text>
            <text
              v-for="(tick, index) in quadrant.yTickLabels"
              :key="`y-${index}`"
              :x="quadrant.left - 10"
              :y="tick.y + 4"
              class="quadrant__tick"
              text-anchor="end"
            >
              {{ tick.text }}
            </text>
            <text :x="quadrant.right" :y="QUAD_HEIGHT - 8" class="quadrant__axis-name" text-anchor="end">
              横轴：滚动 40 日区间涨跌 / 纵轴：年化波动率
            </text>
          </svg>
        </div>

        <div class="state-panel__foot">
          <span class="data-hint">{{ stateMetrics.rangeLabel }} · 样本 {{ stateMetrics.count }} 个交易日</span>
          <span class="state-panel__model">市场状态模型尚未接入，以上为行情派生特征</span>
        </div>
        <button type="button" class="state-panel__cta" @click="emit('open-section', 'monitor')">
          进入市场监控 →
        </button>
      </section>

      <section class="core-panel">
        <div class="core-panel__head">
          <div>
            <p class="eyebrow">Global Core Assets</p>
            <h2 class="section-title">全球核心资产</h2>
          </div>
          <span class="data-hint">最新交易日变化</span>
        </div>

        <div v-if="loading" class="core-panel__loading">核心资产加载中</div>
        <ul v-else class="core-list">
          <li v-for="row in coreRows" :key="row.name">
            <button type="button" class="core-row" @click="emit('open-asset', row.name)">
              <span class="core-row__main">
                <span class="core-row__name">{{ row.name }}</span>
                <span class="core-row__role">{{ row.role }} · {{ row.date }}</span>
              </span>
              <svg v-if="row.spark" viewBox="0 0 100 30" preserveAspectRatio="none" class="core-row__spark">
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
          国债收益率以百分比与基点变化展示，不代表债券投资收益。点击资产进入统一资产详情。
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
          <span class="research-link__hint">模型尚未接入，先查看数据范围</span>
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.overview {
  display: flex;
  flex-direction: column;
  gap: 28px;
}

.overview__hero {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
}

.overview__title {
  margin: 6px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.overview__lede {
  margin: 10px 0 0;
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
  grid-template-columns: minmax(0, 3fr) minmax(320px, 2fr);
  gap: 24px;
  align-items: stretch;
}

.state-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 26px 28px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.state-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.state-panel__switch {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.state-chip {
  padding: 6px 12px;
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
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.state-panel__quadrant {
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-size: var(--fs-aux);
}

.state-panel__headline {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-top: 4px;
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
  font-size: var(--fs-body);
  color: var(--text-secondary);
}

.state-panel__chart {
  margin-top: 4px;
  min-height: 260px;
}

.state-panel__placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 260px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-control);
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.quadrant {
  display: block;
  width: 100%;
  height: auto;
}

.quadrant__bg {
  fill: transparent;
}

.quadrant__zone {
  opacity: 0.55;
}

.quadrant__zone--up-high {
  fill: var(--up-soft);
}

.quadrant__zone--up-low {
  fill: var(--gold-soft);
}

.quadrant__zone--down-low {
  fill: var(--down-soft);
}

.quadrant__zone--down-high {
  fill: var(--purple-soft);
}

.quadrant__axis {
  stroke: var(--chart-zero);
  stroke-width: 1;
}

.quadrant__axis--dashed {
  stroke-dasharray: 5 4;
}

.quadrant__base {
  stroke: var(--border-strong);
  stroke-width: 1;
}

.quadrant__zone-label {
  fill: var(--text-muted);
  font-size: 13px;
}

.quadrant__tick {
  fill: var(--chart-axis);
  font-size: 13px;
}

.quadrant__axis-name {
  fill: var(--text-muted);
  font-size: 13px;
}

.quadrant__path {
  fill: none;
  stroke: var(--text-muted);
  stroke-width: 1.4;
  stroke-opacity: 0.55;
}

.quadrant__dot {
  fill: var(--text-muted);
  fill-opacity: 0.5;
}

.quadrant__current {
  fill: var(--accent);
  stroke: var(--bg-page);
  stroke-width: 2;
}

.quadrant__current-label {
  fill: var(--accent);
  font-size: 13px;
  font-weight: 600;
}

.state-panel__foot {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid var(--border);
}

.state-panel__model {
  font-size: var(--fs-aux);
  color: var(--gold);
}

.state-panel__cta {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
}

.state-panel__cta:hover {
  text-decoration: underline;
}

.core-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 26px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.core-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px;
}

.core-panel__loading {
  padding: 24px 0;
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.core-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.core-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 84px auto;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 12px 10px;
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
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.core-row__role {
  font-size: var(--fs-aux);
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
  gap: 2px;
  min-width: 92px;
}

.core-row__value {
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.core-row__change {
  font-size: var(--fs-small);
  font-weight: 600;
}

.core-row__change.is-neutral {
  color: var(--neutral);
}

.core-row__arrow {
  margin-right: 2px;
}

.core-panel__note {
  margin: 0;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.signals {
  display: flex;
  flex-direction: column;
  gap: 16px;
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
  padding: 22px 24px;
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
  border-color: var(--accent);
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

@media (max-width: 1180px) {
  .overview__top {
    grid-template-columns: minmax(0, 1fr);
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
