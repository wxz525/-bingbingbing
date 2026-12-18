<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'

import { getCalendarEvents } from '@/api/calendar'
import { getMarketRanking, getMarketSeries, listMarketAssets } from '@/api/market'
import type { CalendarEvent } from '@/types/calendar'
import type { MarketAsset, MarketRankingItem, MarketSeries } from '@/types/market'
import { isAbortError } from '@/utils/format'
import {
  annualizedVolatility,
  historicalPercentile,
  MARKET_CATEGORY_ORDER,
  periodStats,
  rollingVolatility,
  validPoints,
  type Point,
} from '@/utils/marketOverview'

const emit = defineEmits<{
  (event: 'open-asset', name: string): void
  (event: 'open-section', section: 'monitor' | 'macro' | 'research' | 'portfolio'): void
  (event: 'open-risk'): void
  (event: 'open-correlation'): void
}>()

/* ------------------------------------------------------------------ *
 * 常量：分类、核心资产、市场状态资产、时间区间
 * ------------------------------------------------------------------ */

// 左侧资产导航的分类顺序（与行情走势左侧列表共用同一常量）
const CATEGORY_ORDER = MARKET_CATEGORY_ORDER

// GLOBAL MARKETS 表格的四个切换标签 → 对应分类集合
const TABLE_TABS: { key: 'equity' | 'commodities' | 'fx' | 'rates'; label: string; categories: string[] }[] = [
  { key: 'equity', label: '权益', categories: ['中国权益', '全球权益'] },
  { key: 'commodities', label: '大宗商品', categories: ['大宗商品'] },
  { key: 'fx', label: '外汇', categories: ['外汇'] },
  { key: 'rates', label: '债券收益率', categories: ['全球债券'] },
]

// 市场状态核心图表的研究资产（有充分历史序列）
const STATE_ASSETS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']


type RangeKey = '1m' | '3m' | '6m' | '1y' | '3y' | 'all'

const RANGE_OPTIONS: { key: RangeKey; label: string; days: number | null }[] = [
  { key: '1m', label: '1个月', days: 31 },
  { key: '3m', label: '3个月', days: 92 },
  { key: '6m', label: '6个月', days: 183 },
  { key: '1y', label: '1年', days: 366 },
  { key: '3y', label: '3年', days: 1096 },
  { key: 'all', label: '全部', days: null },
]

/* ------------------------------------------------------------------ *
 * 状态
 * ------------------------------------------------------------------ */

const assets = ref<MarketAsset[]>([])
const seriesMap = shallowRef<Record<string, MarketSeries>>({})
const ranking = ref<MarketRankingItem[]>([])
const macroEvents = ref<CalendarEvent[]>([])

const stateAsset = ref('沪深300')
const stateRange = ref<RangeKey>('1y')
const activeTableTab = ref<'equity' | 'commodities' | 'fx' | 'rates'>('equity')
const favoriteKey = 'wanhui-market-favorites'
function readFavorites(): string[] {
  try {
    const saved = JSON.parse(localStorage.getItem(favoriteKey) || '[]')
    if (Array.isArray(saved)) return saved.filter(name => typeof name === 'string')
  } catch { /* Storage may be unavailable. */ }
  return []
}
const favorites = ref(readFavorites())
const favoritesOnly = ref(false)
function toggleFavorite() {
  const name = stateAsset.value
  favorites.value = favorites.value.includes(name)
    ? favorites.value.filter(item => item !== name)
    : [...favorites.value, name]
  try { localStorage.setItem(favoriteKey, JSON.stringify(favorites.value)) } catch { /* Session only */ }
}
const sampleMode = import.meta.env.VITE_SAMPLE_DATA === 'true'
const searchInput = ref<HTMLInputElement>()
const copied = ref('')
function browseAssets() {
  favoritesOnly.value = false
  navQuery.value = ''
  searchInput.value?.focus()
}
async function copyQuote() {
  try {
    await navigator.clipboard.writeText([sampleMode ? '模拟数据' : '', stateAsset.value, quote.value.code, quote.value.latest, rangeOption.value.label, stateHeadline.value].filter(Boolean).join(' '))
    copied.value = '行情已复制'
  } catch { copied.value = '未能复制行情' }
  window.setTimeout(() => { copied.value = '' }, 2200)
}
const navQuery = ref('')

const loading = ref(true)
const errorMessage = ref('')
const macroLoading = ref(false)

let controller: AbortController | null = null

/* ------------------------------------------------------------------ *
 * 数据获取
 * ------------------------------------------------------------------ */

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

// Prioritize the chart and risk summary. Leave capacity for navigation
// and move any newly selected asset to the front of the next batch.
const pendingNames = ref<string[]>([])
async function loadRemaining(signal: AbortSignal) {
  while (pendingNames.value.length && !signal.aborted) {
    await new Promise(resolve => setTimeout(resolve, 1600))
    if (signal.aborted) return
    const batch = pendingNames.value.slice(0, 2)
    const results = await Promise.all(batch.map(name => getMarketSeries(name, signal).catch(() => null)))
    if (signal.aborted) return
    const next = { ...seriesMap.value }
    results.forEach((series, i) => {
      if (series) next[batch[i]] = series
    })
    seriesMap.value = next
    pendingNames.value = pendingNames.value.filter(name => !batch.includes(name))
  }
}

async function loadAll(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''

  try {
    const assetResponse = await listMarketAssets(signal)
    const allNames = assetResponse.items.map((item) => item.name)
    const preferred = ['中证1000', ...STATE_ASSETS, ...allNames]
    const ordered = [...new Set(preferred)].filter(name => allNames.includes(name))
    const first = ordered.slice(0, 9)
    const seriesList = await Promise.all(
      first.map((name) => getMarketSeries(name, signal).catch(() => null)),
    )

    if (signal.aborted) return
    const map: Record<string, MarketSeries> = {}
    seriesList.forEach((item, index) => {
      if (item) {
        map[first[index]] = item
      }
    })
    if (!Object.keys(map).length) {
      throw new Error('核心资产序列暂不可用')
    }
    assets.value = assetResponse.items
    if (!seriesMap.value[stateAsset.value]) {
      selectAsset(['中证1000', stateAsset.value, ...allNames].find(name => map[name]?.points.length) ?? stateAsset.value)
    }
    seriesMap.value = map
    loading.value = false

    void loadSecondary(signal)
    pendingNames.value = ordered.slice(first.length)
    void loadRemaining(signal)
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

  void loadMacroEvents(signal)
}

async function loadMacroEvents(signal: AbortSignal): Promise<void> {
  macroLoading.value = true
  try {
    const first = await getCalendarEvents({ limit: 1 }, signal)
    const total = first.total
    if (total > 0) {
      const latest = await getCalendarEvents({ limit: 5, offset: Math.max(0, total - 5) }, signal)
      macroEvents.value = [...latest.items].reverse()
    } else {
      macroEvents.value = []
    }
  } catch (error) {
    if (!isAbortError(error)) {
      macroEvents.value = []
    }
  } finally {
    macroLoading.value = false
  }
}

onMounted(loadAll)

onBeforeUnmount(() => {
  controller?.abort()
})

/* ------------------------------------------------------------------ *
 * 格式化
 * ------------------------------------------------------------------ */

function formatNumber(value: number, digits = 2): string {
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPercent(value: number, digits = 2): string {
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function toneOf(value: number): 'up' | 'down' | 'flat' {
  return value > 0 ? 'up' : value < 0 ? 'down' : 'flat'
}

/* ------------------------------------------------------------------ *
 * 涨跌幅与收益率 bp 指标
 * ------------------------------------------------------------------ */

const rankingMap = computed<Record<string, number>>(() => {
  const map: Record<string, number> = {}
  for (const item of ranking.value) {
    map[item.name] = item.return_rate
  }
  return map
})

/** 国债收益率资产的变化量（bp），用最近两个有效点位之差 */
function yieldBp(name: string): number | null {
  const points = seriesPoints(name)
  if (points.length < 2) {
    return null
  }
  const delta = points[points.length - 1][1] - points[points.length - 2][1]
  return delta * 100
}

interface NavAsset {
  code: string | null
  latest: string
  name: string
  category: string
  field: string
  metric: string
  tone: 'up' | 'down' | 'flat' | 'neutral'
}

/** 左侧导航分组：按分类，每个资产带一个代表性指标（涨跌幅或收益率 bp） */
const navGroups = computed<{ category: string; items: NavAsset[] }[]>(() => {
  const query = navQuery.value.trim().toLowerCase()
  const filtered = query
    ? assets.value.filter(asset => asset.name.toLowerCase().includes(query) || asset.wind_code?.toLowerCase().includes(query))
    : assets.value

  const groups: { category: string; items: NavAsset[] }[] = []
  for (const category of CATEGORY_ORDER) {
    const items = filtered
      .filter(asset => asset.category === category && (!favoritesOnly.value || favorites.value.includes(asset.name)))
      .map((asset) => {
        const history = seriesPoints(asset.name)
        const latest = quoteText(asset.name, history[history.length - 1]?.[1])
        const isYield = asset.field === 'yield'
        if (isYield) {
          const bp = yieldBp(asset.name)
          return {
            name: asset.name,
            category: asset.category,
            field: asset.field,
            code: asset.wind_code,
            latest,
            metric: bp === null ? '--' : `${bp >= 0 ? '+' : ''}${bp.toFixed(1)} bp`,
            tone: 'neutral' as const,
          }
        }
        const rate = rankingMap.value[asset.name]
        return {
          name: asset.name,
          category: asset.category,
          field: asset.field,
          code: asset.wind_code,
          latest,
          metric: rate === undefined ? '--' : formatPercent(rate, 2),
          tone: rate === undefined ? 'flat' : toneOf(rate),
        }
      })
    if (items.length) {
      groups.push({ category, items })
    }
  }
  return groups
})

function selectAsset(name: string): void {
  hoverIndex.value = null
  stateAsset.value = name
  if (pendingNames.value.includes(name)) {
    pendingNames.value = [name, ...pendingNames.value.filter(item => item !== name)]
  }
}

/* ------------------------------------------------------------------ *
 * GLOBAL MARKETS 表格
 * ------------------------------------------------------------------ */

const tableAssets = computed<MarketAsset[]>(() => {
  const categories = TABLE_TABS.find((tab) => tab.key === activeTableTab.value)?.categories ?? []
  return assets.value.filter((asset) => categories.includes(asset.category))
})

interface TableRow {
  name: string
  category: string
  field: string
  latestText: string
  changeText: string
  tone: 'up' | 'down' | 'flat' | 'neutral'
}

const tableRows = computed<TableRow[]>(() =>
  tableAssets.value.map((asset) => {
    const points = seriesPoints(asset.name)
    const recent = points.slice(-2)
    if (recent.length < 2) {
      return {
        name: asset.name,
        category: asset.category,
        field: asset.field,
        latestText: '--',
        changeText: '--',
        tone: 'flat' as const,
      }
    }
    const isYield = asset.field === 'yield'
    const [prev, last] = recent
    if (isYield) {
      const delta = last[1] - prev[1]
      return {
        name: asset.name,
        category: asset.category,
        field: asset.field,
        latestText: `${formatNumber(last[1])}%`,
        changeText: `${delta >= 0 ? '+' : ''}${(delta * 100).toFixed(1)} bp`,
        tone: 'neutral' as const,
      }
    }
    const ratio = prev[1] === 0 ? 0 : last[1] / prev[1] - 1
    return {
      name: asset.name,
      category: asset.category,
      field: asset.field,
      latestText: formatNumber(last[1]),
      changeText: formatPercent(ratio, 2),
      tone: toneOf(ratio),
    }
  }),
)

/* ------------------------------------------------------------------ *
 * MARKET STATE 核心图表与派生特征
 * ------------------------------------------------------------------ */

const rangeOption = computed(
  () => RANGE_OPTIONS.find((item) => item.key === stateRange.value) ?? RANGE_OPTIONS.find(item => item.key === '1y')!,
)

const stateAllPoints = computed(() => seriesPoints(stateAsset.value))
const statePoints = computed(() => sliceByRange(stateAllPoints.value, rangeOption.value.days))
function quoteText(name: string, value?: number) {
  if (value == null) return '—'
  return formatNumber(value) + (assets.value.find(asset => asset.name === name)?.field === 'yield' ? '%' : '')
}
const quote = computed(() => {
  const prices = statePoints.value.map(point => point[1])
  const display = (value?: number) => quoteText(stateAsset.value, value)
  return {
    code: assets.value.find(asset => asset.name === stateAsset.value)?.wind_code,
    latest: display(prices[prices.length - 1]),
    high: prices.length ? display(Math.max(...prices)) : '—',
    low: prices.length ? display(Math.min(...prices)) : '—',
  }
})
const stateStats = computed(() => periodStats(statePoints.value))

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

const stateHeadline = computed(() => {
  const stats = stateStats.value
  if (!stats || stats.changePct === null) {
    return '--'
  }
  return formatPercent(stats.changePct, 2)
})

const stateTrendLabel = computed(() => {
  const stats = stateStats.value
  if (!stats || stats.changePct === null) {
    return '样本不足'
  }
  if (Math.abs(stats.changePct) < 0.005) {
    return '区间震荡'
  }
  return stats.changePct >= 0 ? '区间上涨' : '区间下跌'
})

/* 大型历史行情面积图（复用现有 SVG 绘制） */
const CHART_W = 960
const CHART_H = 326
const CHART_PAD = { left: 6, right: 64, top: 14, bottom: 30 }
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

  const xFor = (index: number) => CHART_PAD.left + (index / (points.length - 1)) * chartPlotWidth
  const yFor = (value: number) => CHART_PAD.top + (1 - (value - min) / (max - min)) * chartPlotHeight

  const line = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(point[1]).toFixed(1)}`)
    .join(' ')
  const area = `${line} L${xFor(points.length - 1).toFixed(1)},${(CHART_PAD.top + chartPlotHeight).toFixed(1)} L${xFor(0).toFixed(1)},${(CHART_PAD.top + chartPlotHeight).toFixed(1)} Z`

  const rising = points[points.length - 1][1] >= points[0][1]

  const yTicks = Array.from({ length: 6 }, (_, index) => {
    const value = min + ((max - min) * index) / 5
    return { value, y: yFor(value), text: formatNumber(value, value >= 1000 ? 0 : 2) }
  })

  const months = new Map<string, number>()
  points.forEach(([date], index) => {
    const key = date.slice(0, 7)
    if (!months.has(key)) months.set(key, index)
  })
  const ratios = [0, 0.25, 0.5, 0.75, 1]
  const xTicks = stateRange.value === '1y' && months.size >= 10
    ? Array.from(months.entries()).slice(-12).map(([month, index]) => ({
        x: xFor(index), index, text: Number(month.slice(5)) + '月',
      }))
    : ratios.map((ratio) => {
    const index = Math.round((points.length - 1) * ratio)
    return { index, x: xFor(index), text: points[index][0] }
  })

  return { points, line, area, rising, yTicks, xTicks, xFor, yFor, firstDate: points[0][0], lastDate: points[points.length - 1][0] }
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
  const index = Math.round(((ratio * CHART_W - CHART_PAD.left) / chartPlotWidth) * (points.length - 1))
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
    valueText: formatNumber(point[1]),
    changeText: previous === null || previous === 0 ? '--' : formatPercent(point[1] / previous - 1, 2),
    changeTone: previous === null ? 'flat' : point[1] > previous ? 'up' : point[1] < previous ? 'down' : 'flat',
    x: chart.xFor(index),
    y: chart.yFor(point[1]),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(point[1]) / CHART_H) * 100,
  }
})



function setRange(key: RangeKey): void {
  stateRange.value = key
  hoverIndex.value = null
}

/* ------------------------------------------------------------------ *
 * 风险信号（波动率历史分位最高资产）
 * ------------------------------------------------------------------ */

const riskSignal = computed<{ name: string; percentile: number } | null>(() => {
  let best: { name: string; percentile: number } | null = null
  for (const name of STATE_ASSETS) {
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

function macroFactText(event: CalendarEvent): string {
  if (event.fact_raw) {
    return event.fact_raw
  }
  if (event.indicator_fact !== null && event.indicator_fact !== undefined) {
    return String(event.indicator_fact)
  }
  return '—'
}
</script>

<template>
  <div class="overview">
    <div v-if="errorMessage" class="overview__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="loadAll">重新加载</button>
    </div>

    <div class="overview__shell">
      <!-- 左侧：资产导航 -->
      <aside class="markets-nav">
        <div class="markets-nav__search">
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><circle cx="10" cy="10" r="8"/><path d="m16 16 6 6"/></svg>
          <input
            ref="searchInput" v-model="navQuery" @input="favoritesOnly = false"
            type="search"
            class="markets-nav__input"
            placeholder="搜索资产"
            aria-label="搜索资产"
          />
        </div>
        <div class="list-filter">
          <button type="button" :aria-pressed="!favoritesOnly" @click="favoritesOnly = false">全部</button>
          <button type="button" :aria-pressed="favoritesOnly" @click="favoritesOnly = true">自选</button>
          <button class="add-asset" type="button" aria-label="搜索资产并用星标添加自选" title="搜索资产并用星标添加自选" @click="browseAssets">＋</button>
        </div>
        <div class="markets-nav__scroll">
          <div v-for="group in navGroups" :key="group.category" class="markets-group">
            <div class="markets-group__label">{{ group.category }}</div>
            <ul class="markets-group__list">
              <li v-for="item in group.items" :key="item.name">
                <button
                  type="button"
                  class="markets-row"
                  :class="{ 'markets-row--active': stateAsset === item.name }"
                  @click="selectAsset(item.name)"
                >
                  <span class="markets-row__name">{{ item.name }}<small v-if="item.code" class="wind-code">{{ item.code }}</small></span>
                  <span class="markets-row__metric" :class="item.tone === 'neutral' ? '' : `is-${item.tone}`">
                    <span>{{ item.latest }}</span><small>{{ item.metric }}</small>
                  </span>
                </button>
              </li>
            </ul>
          </div>
          <div v-if="!navGroups.length" class="markets-nav__empty">{{ favoritesOnly && !favorites.length ? '点击资产名称旁的星标添加自选' : '无匹配资产' }}</div>
        </div>
      </aside>

      <!-- 中间：核心研究区 -->
      <main class="workspace">
        <!-- MARKET STATE -->
        <section class="panel market-state">
          <div class="panel__head">
            <div>
              <h1 class="market-state__title">{{ stateAsset }}
                <span v-if="quote.code" class="wind-code">{{ quote.code }}</span>
                <button type="button" class="favorite" :aria-pressed="favorites.includes(stateAsset)" aria-label="自选资产" @click="toggleFavorite">
                  <svg width="21" height="21" viewBox="0 0 24 24" stroke="currentColor" stroke-linejoin="round" stroke-width="1.5" :fill="favorites.includes(stateAsset) ? 'currentColor' : 'none'"><path d="M12 2.5l3 6.2 6.8 1-4.9 4.8 1.2 6.8-6.1-3.2-6.1 3.2 1.2-6.8-4.9-4.8 6.8-1z"/></svg>
                </button>
              </h1>
              <small v-if="sampleMode" class="sample-note">模拟数据 · 本地联调</small>
            </div>
            <div class="quote-tools">
              <button type="button" title="复制行情" aria-label="复制行情" @click="copyQuote">
                <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="5" cy="12" r="3"/><circle cx="18" cy="5" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8 10.5 7-4m-7 7 7 4"/></svg>
              </button>
              <details>
                <summary aria-label="更多操作">•••</summary>
                <button type="button" @click="emit('open-asset', stateAsset)">进入市场监控</button>
              </details>
              <span v-if="copied" role="status">{{ copied }}</span>
            </div>
          </div>

          <div class="market-state__metrics">
            <div class="market-state__primary">
              <span class="quote-price">{{ quote.latest }}</span>
              <span class="market-state__metric" :class="(stateStats?.changePct ?? 0) >= 0 ? 'is-up' : 'is-down'">
                {{ stateHeadline }}
              </span>
              <span class="market-state__caption">{{ stateRange === '1y' ? '过去一年' : rangeOption.label + '区间涨跌幅' }}</span>
            </div>
          </div>
          <div class="market-state__controls">
            <div class="market-state__ranges" role="group" aria-label="时间区间">
              <button
                v-for="option in RANGE_OPTIONS"
                :key="option.key"
                type="button"
                class="chip chip--range"
                :class="{ 'chip--active': stateRange === option.key }"
                @click="setRange(option.key)"
              >
                {{ option.label }}
              </button>
            </div>
          </div>

          <div class="market-state__chart">
            <div v-if="loading || pendingNames.includes(stateAsset)" class="placeholder">行情序列加载中</div>
            <div v-else-if="!priceChart" class="placeholder">该资产在所选区间内的历史样本不足</div>
            <template v-else>
              <svg :viewBox="`0 0 ${CHART_W} ${CHART_H}`" class="state-chart" role="img" :aria-label="`${stateAsset} ${rangeOption.label}价格走势`" @mousemove="handleChartMove" @mouseleave="clearChartHover">
                <line v-for="(tick, index) in priceChart.yTicks" :key="`gy-${index}`" :x1="CHART_PAD.left" :x2="CHART_W - CHART_PAD.right" :y1="tick.y" :y2="tick.y" class="state-chart__grid" />
                <text v-for="(tick, index) in priceChart.yTicks" :key="`ty-${index}`" :x="CHART_W - CHART_PAD.right + 8" :y="tick.y + 4" class="state-chart__tick" text-anchor="start">{{ tick.text }}</text>
                <text v-for="(tick, index) in priceChart.xTicks" :key="`tx-${index}`" :x="tick.x" :y="CHART_H - 10" class="state-chart__tick" :text-anchor="index === 0 ? 'start' : index === priceChart.xTicks.length - 1 ? 'end' : 'middle'">{{ tick.text }}</text>
                <defs>
                  <linearGradient id="overview-fill" x2="0" y2="1">
                    <stop :stop-color="priceChart.rising ? 'var(--up)' : 'var(--down)'" class="area-top" stop-opacity=".16" />
                    <stop offset="1" :stop-color="priceChart.rising ? 'var(--up)' : 'var(--down)'" stop-opacity="0" />
                  </linearGradient>
                </defs>
                <path :d="priceChart.area" class="state-chart__area" :class="priceChart.rising ? 'state-chart__area--up' : 'state-chart__area--down'" />
                <path :d="priceChart.line" class="state-chart__line" :class="priceChart.rising ? 'state-chart__line--up' : 'state-chart__line--down'" />
                <line v-if="hoverPoint" :x1="hoverPoint.x" :x2="hoverPoint.x" :y1="CHART_PAD.top" :y2="CHART_H - CHART_PAD.bottom" class="state-chart__crosshair" />
                <circle v-if="hoverPoint" :cx="hoverPoint.x" :cy="hoverPoint.y" r="4.5" class="state-chart__hover-dot" :class="priceChart.rising ? 'state-chart__hover-dot--up' : 'state-chart__hover-dot--down'" />
              </svg>
              <div v-if="hoverPoint" class="state-chart__tooltip" :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }">
                <span class="state-chart__tooltip-date">{{ hoverPoint.date }}</span>
                <span class="state-chart__tooltip-value">{{ hoverPoint.valueText }}</span>
                <span class="state-chart__tooltip-change" :class="`is-${hoverPoint.changeTone}`">单日 {{ hoverPoint.changeText }}</span>
              </div>
            </template>
          </div>
            <div class="market-state__aux" :aria-label="stateTrendLabel">

              <div class="aux-item">
                <span class="aux-item__label">20 日年化波动</span>
                <span class="aux-item__value">
                  {{ currentVol === null ? '--' : `${(currentVol * 100).toFixed(1)}%` }}
                </span>
              </div>
              <div class="aux-item">
                <span class="aux-item__label">波动分位</span>
                <span class="aux-item__value">
                  {{ volPercentile === null ? '--' : `${volPercentile.toFixed(0)}%` }}
                </span>
              </div>
              <div class="aux-item"><span class="aux-item__label">区间最高</span><span class="aux-item__value">{{ quote.high }}</span></div>
              <div class="aux-item"><span class="aux-item__label">区间最低</span><span class="aux-item__value">{{ quote.low }}</span></div>
            </div>
        </section>

        <!-- GLOBAL MARKETS -->
        <section class="panel global-markets">
          <div class="panel__head">
            <div>
              <h2 class="section-title">全球核心资产</h2>
            </div>
            <div class="global-markets__tabs" role="group" aria-label="资产类别">
              <button v-for="tab in TABLE_TABS" :key="tab.key" type="button" class="chip chip--range" :class="{ 'chip--active': activeTableTab === tab.key }" @click="activeTableTab = tab.key">
                {{ tab.label }}
              </button>
            </div>
          </div>

          <div v-if="loading" class="placeholder">核心资产加载中</div>
          <table v-else class="assets-table">
            <thead>
              <tr>
                <th class="assets-table__name">资产</th>
                <th class="assets-table__num">最新</th>
                <th class="assets-table__num">变化</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in tableRows" :key="row.name" class="assets-table__row" @click="emit('open-asset', row.name)">
                <td class="assets-table__name">{{ row.name }}</td>
                <td class="assets-table__num">{{ row.latestText }}</td>
                <td class="assets-table__num" :class="row.tone === 'neutral' ? '' : `is-${row.tone}`">{{ row.changeText }}</td>
              </tr>
            </tbody>
          </table>
        </section>


      <!-- 右侧：关注信息栏 -->
      <aside class="watchbar">
        <!-- RISK MONITOR -->
        <section class="panel watch-module">
          <div class="watch-module__head">
            <span class="section-title">风险监测</span>
          </div>
          <div v-if="riskSignal" class="risk-item">
            <div class="risk-item__name">{{ riskSignal.name }}</div>
            <div class="risk-item__value">波动率处于历史 {{ riskSignal.percentile.toFixed(0) }}% 分位</div>
            <button type="button" class="ghost-link" @click="emit('open-risk')">进入风险中心 →</button>
          </div>
          <p v-else class="watch-module__empty">当前暂无符合监测规则的风险事件。</p>
        </section>

        <!-- MACRO EVENTS -->
        <section class="panel watch-module">
          <div class="watch-module__head">
            <span class="section-title">宏观事件</span>
          </div>
          <div v-if="macroLoading" class="watch-module__empty">宏观事件加载中</div>
          <ul v-else-if="macroEvents.length" class="macro-list">
            <li v-for="event in macroEvents" :key="event.event_id" class="macro-list__row">
              <span class="macro-list__date">{{ event.occur_date }}</span>
              <span class="macro-list__name">{{ event.indicator_name }}</span>
              <span class="macro-list__fact">实际值 {{ macroFactText(event) }}</span>
            </li>
          </ul>
          <p v-else class="watch-module__empty">暂无宏观事件数据。</p>
          <button type="button" class="ghost-link ghost-link--center" @click="emit('open-section', 'macro')">进入宏观与事件 →</button>
        </section>
      </aside>
      </main>
    </div>
  </div>
</template>

<style scoped>
.overview {
  display: flex;
  flex-direction: column;
  gap: 14px;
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

.link-button,
.ghost-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.link-button:hover,
.ghost-link:hover {
  text-decoration: underline;
}

/* 资产导航与行情工作区 */
.overview__shell {
  display: grid;
  grid-template-columns: 224px minmax(0, 1fr) 284px;
  gap: 20px;
  align-items: start;
}

/* ---------- 左侧 MARKETS 导航 ---------- */
.markets-nav {
  position: sticky;
  top: 96px;
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 116px);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.markets-nav__search {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}

.markets-nav__input {
  width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  color: var(--text-primary);
  font-size: var(--fs-aux);
}

.markets-nav__input:focus {
  outline: none;
  border-color: var(--accent);
}

.markets-nav__scroll {
  flex: 1;
  overflow-y: auto;
  padding: 6px 0 12px;
}

.markets-nav__empty {
  padding: 16px;
  color: var(--text-muted);
  font-size: var(--fs-aux);
}

.markets-group__label {
  padding: 10px 16px 5px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--text-faint);
}

.markets-group__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.markets-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 6px 16px;
  border: 0;
  border-left: 2px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.markets-row:hover {
  background: var(--hover-bg);
  color: var(--hover-text);
}

.markets-row--active {
  border-left-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.markets-row__name {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-small);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.markets-row__metric {
  font-size: 13px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

/* ---------- 中间工作区 ---------- */
.workspace {
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-width: 0;
}

.panel {
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px 0;
}

.panel__head .section-title {
  font-size: var(--fs-h1);
}

.market-state__title {
  margin: 2px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.market-state__controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 14px 20px 0;
}



.market-state__ranges {
  display: inline-flex;
}

.chip {
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}

.chip:hover {
  color: var(--hover-text);
  border-color: var(--hover-border);
  background: var(--hover-bg);
}

.chip--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.chip--range {
  border-radius: 0;
}

.chip--range:first-child {
  border-radius: var(--radius-control) 0 0 var(--radius-control);
}

.chip--range:last-child {
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.chip--range + .chip--range {
  margin-left: -1px;
}

.market-state__metrics {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 32px;
  padding: 16px 20px 0;
}

.market-state__primary {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.market-state__metric {
  font-size: var(--fs-hero);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.05;
}

.market-state__caption {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.market-state__aux {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
}

.aux-item {
  display: flex;
  flex-direction: column;
}

.aux-item__label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.aux-item__value {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.market-state__chart {
  position: relative;
  padding: 8px 12px 12px;
}

.placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 120px;
  margin: 12px 20px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-control);
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.state-chart {
  display: block;
  width: 100%;
  height: auto;
}

.state-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.state-chart__tick {
  fill: var(--chart-axis);
  font-size: 16px;
}

.state-chart__area { fill: url(#overview-fill); }

.state-chart__line {
  fill: none;
  stroke-width: 1.7;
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

/* ---------- GLOBAL MARKETS 表格 ---------- */
.global-markets__tabs {
  display: inline-flex;
}

.assets-table {
  width: 100%;
  margin-top: 14px;
  border-collapse: collapse;
  font-variant-numeric: tabular-nums;
}

.assets-table thead th {
  padding: 8px 20px;
  border-top: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-aux);
  font-weight: 600;
  color: var(--text-muted);
  text-align: left;
}

.assets-table .assets-table__num {
  text-align: right;
}

.assets-table__row {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.assets-table__row:hover {
  background: var(--hover-bg);
}

.assets-table td {
  padding: 9px 20px;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
}

.assets-table td:first-child {
  color: var(--text-primary);
  font-weight: 500;
}

.assets-table td.assets-table__num {
  color: var(--text-primary);
  text-align: right;
}

/* ---------- 右侧关注栏 ---------- */
.watchbar {
  position: sticky;
  top: 96px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-height: calc(100vh - 116px);
  overflow-y: auto;
}

.watch-module {
  padding: 16px 18px;
}

.watch-module__head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 12px;
}

.watch-module__head .section-title {
  font-size: var(--fs-h2);
}

.watch-module__empty {
  margin: 0;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-muted);
}

.risk-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.risk-item__name {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.risk-item__value {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.macro-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.macro-list__row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
}

.macro-list__row:last-child {
  border-bottom: 0;
}

.macro-list__date {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.macro-list__name {
  font-size: var(--fs-small);
  line-height: 1.4;
  color: var(--text-primary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.macro-list__fact {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.watch-module .ghost-link {
  margin-top: 10px;
}

.watch-module .ghost-link--center {
  display: block;
  width: 100%;
  text-align: center;
}

/* ---------- 响应式 ---------- */
.overview__shell {
  grid-template-columns: clamp(235px,20vw,295px) minmax(0,1fr);
  gap: 0;
}
.overview .panel { border: 0; background: transparent; border-radius: 0; }
.overview .markets-nav {
  position: sticky;
  top: 76px;
  height: calc(100dvh - 76px);
  max-height: none;
  border: 0;
  border-right: 1px solid var(--border);
  border-radius: 0;
  background: var(--bg-page);
  padding: 14px 12px 0 0;
}
.markets-nav .markets-nav__search { border: 0; padding: 6px; }
.markets-nav .markets-nav__input { background: var(--bg-panel); border: 0; height: 36px; padding-inline: 12px; }
.list-filter { display: flex; gap: 6px; padding: 6px; }
.favorite,.list-filter button {
  border: 0;
  color: var(--text-muted);
  background: transparent;
  cursor: pointer;
  padding: 4px 12px;
  border-radius: 6px;
}
.list-filter button[aria-pressed=true],.list-filter button:hover,.favorite:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.markets-nav .markets-row { border: 0; border-radius: 8px; padding: 9px 14px; }
.markets-nav .markets-row--active { background: var(--bg-hover); box-shadow: none; }
.markets-nav .markets-row__name { font-size: 15px; font-weight: 400; text-align: left; }
.wind-code { display: block; font-size: 13px; color: var(--text-muted); }
.markets-row__metric { display: grid; text-align: right; gap: 2px; }
.markets-row__metric span { color: var(--text-primary); font-size: 14px; }
.markets-row__metric small { font-size: 12px; font-weight: 400; }
.workspace { padding: 12px 0 0 clamp(0px,1vw,18px); }
.market-state .market-state__title { display: flex; align-items: center; font-size: 24px; font-weight: 500; }
.favorite { display: inline-flex; padding: 6px; margin-left: 6px; }
.favorite[aria-pressed=true] { color: var(--text-primary); }
.market-state .market-state__primary { flex-wrap: wrap; gap: 6px 14px; }
.quote-price { font-size: 40px; font-weight: 500; line-height: 1.16; letter-spacing: -.035em; }
.market-state .market-state__metric { font-size: 18px; font-weight: 400; }
.market-state .market-state__ranges { gap: 6px; flex-wrap: wrap; }
.overview .chip.chip--range {
  border: 0;
  border-radius: 6px;
  margin: 0;
  font-size: 14px;
  padding: 6px 13px;
  font-weight: 400;
  box-shadow: none;
}
.overview .chip.chip--active { background: var(--bg-hover); color: var(--text-primary); }
.market-state .market-state__chart { padding: 0; margin: 18px 16px; }
.market-state .market-state__aux {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px 8%;
  padding: 10px 20px 24px;
}
.market-state .aux-item { flex-direction: row; justify-content: space-between; align-items: baseline; }
.market-state .aux-item__value { font-size: 16px; font-weight: 500; }
.market-state .aux-item__label { font-size: 14px; }
.workspace .global-markets, .workspace .watchbar { border-top: 1px solid var(--border); }
.workspace .watchbar { display: grid; position: static; grid-template-columns: 1fr 1fr; max-height: none; }
@media (max-width: 760px) {
  .overview__shell { grid-template-columns: minmax(0,1fr); }
  .overview .markets-nav { position: static; height: 215px; padding: 0; border: 0; border-bottom: 1px solid var(--border); }
  .workspace { padding: 0; }
  .workspace .watchbar,.market-state .market-state__aux { grid-template-columns: 1fr; }
  .workspace .panel__head,.market-state .market-state__controls,.market-state .market-state__metrics,.market-state .market-state__aux { padding-inline: 4px; }
  .overview .chip.chip--range { padding-inline: 7px; }
  .market-state .market-state__chart { margin-inline: 0; }
  .market-state .state-chart__tick { font-size: 23px; }
}
</style>
