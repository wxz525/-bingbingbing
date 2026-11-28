<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { getMarketSeries, listMarketAssets } from '@/api/market'
import { useTheme } from '@/composables/useTheme'
import type { MarketAsset } from '@/types/market'
import { isAbortError } from '@/utils/format'
import { validPoints, type Point } from '@/utils/marketOverview'
import {
  MAX_PORTFOLIO_ASSETS,
  MIN_COMMON_DATES,
  MIN_PORTFOLIO_ASSETS,
  alignPrices,
  assetEligibility,
  assetPerformance,
  computePortfolio,
  equalWeights,
  portfolioCorrelation,
  slicePointsByDays,
  validatePortfolio,
  type AlignedPrices,
  type PortfolioResult,
  type PortfolioWeight,
} from '@/utils/portfolio'

type RangeKey = '1y' | '3y' | 'all'

const RANGES: { key: RangeKey; label: string; days: number | null }[] = [
  { key: '1y', label: '近1年', days: 366 },
  { key: '3y', label: '近3年', days: 1096 },
  { key: 'all', label: '全部', days: null },
]

const DEFAULT_ASSETS = ['沪深300', '标普500']
const BENCHMARK_OPTIONS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']

const { isDark } = useTheme()

const assets = ref<MarketAsset[]>([])
const seriesCache = ref<Record<string, Point[]>>({})
const selected = ref<PortfolioWeight[]>(equalWeights(DEFAULT_ASSETS))
const pendingName = ref('')
const range = ref<RangeKey>('1y')
const benchmark = ref('沪深300')
const chartRange = ref<RangeKey>('1y')

const result = ref<PortfolioResult | null>(null)
const alignedSnapshot = ref<AlignedPrices | null>(null)
const generating = ref(false)
const generateError = ref('')
const loading = ref(true)
const loadError = ref('')

let controller: AbortController | null = null

const rangeDays = computed(() => RANGES.find((item) => item.key === range.value)?.days ?? null)

const eligibleGroups = computed(() => {
  const map = new Map<string, MarketAsset[]>()
  for (const asset of assets.value) {
    if (!assetEligibility(asset).eligible) {
      continue
    }
    const list = map.get(asset.category) ?? []
    list.push(asset)
    map.set(asset.category, list)
  }
  return [...map.entries()].map(([category, items]) => ({
    category,
    items: [...items].sort((left, right) => (left.name < right.name ? -1 : 1)),
  }))
})

const eligibleCount = computed(() =>
  assets.value.filter((asset) => assetEligibility(asset).eligible).length,
)

const priceCount = computed(() => assets.value.filter((asset) => asset.field === 'close').length)
const yieldCount = computed(() => assets.value.filter((asset) => asset.field === 'yield').length)

const selectedNames = computed(() => selected.value.map((item) => item.name))

const validation = computed(() => validatePortfolio(selected.value))

const totalWeight = computed(() =>
  selected.value.reduce((sum, item) => sum + (Number.isFinite(item.weight) ? item.weight : 0), 0),
)

const totalValid = computed(() => validation.value.valid)

function assetColor(index: number): string {
  return `var(--asset-${(index % 8) + 1})`
}

async function ensureSeries(name: string): Promise<void> {
  if (seriesCache.value[name]?.length) {
    return
  }
  const series = await getMarketSeries(name).catch(() => null)
  if (series) {
    seriesCache.value = { ...seriesCache.value, [name]: validPoints(series.points) }
  }
}

async function load(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  loadError.value = ''
  try {
    const response = await listMarketAssets(controller.signal)
    assets.value = response.items
    await Promise.all([...DEFAULT_ASSETS, benchmark.value].map(ensureSeries))
    loading.value = false
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    loading.value = false
    loadError.value = error instanceof Error ? error.message : '资产清单加载失败'
  }
}

onMounted(load)

onBeforeUnmount(() => {
  controller?.abort()
})

watch(
  selected,
  () => {
    // 配置变化后旧结果不再对应当前组合，清除以避免误导
    result.value = null
    alignedSnapshot.value = null
    generateError.value = ''
  },
  { deep: true },
)

watch([range, benchmark], () => {
  result.value = null
  alignedSnapshot.value = null
  generateError.value = ''
})

function onAddAsset(name: string): void {
  if (!name) {
    return
  }
  if (selected.value.some((item) => item.name === name)) {
    pendingName.value = ''
    return
  }
  if (selected.value.length >= MAX_PORTFOLIO_ASSETS) {
    generateError.value = `最多选择 ${MAX_PORTFOLIO_ASSETS} 个资产`
    pendingName.value = ''
    return
  }
  selected.value = equalWeights([...selectedNames.value, name])
  pendingName.value = ''
  void ensureSeries(name)
}

function removeAsset(name: string): void {
  selected.value = equalWeights(selectedNames.value.filter((item) => item !== name))
}

function equalize(): void {
  selected.value = equalWeights(selectedNames.value)
}

function clearAll(): void {
  selected.value = []
}

async function generate(): Promise<void> {
  const check = validatePortfolio(selected.value)
  if (!check.valid) {
    generateError.value = check.message
    return
  }
  generating.value = true
  generateError.value = ''
  result.value = null
  alignedSnapshot.value = null

  try {
    const names = [...new Set([...selectedNames.value, benchmark.value])]
    await Promise.all(names.map(ensureSeries))
    const missing = names.filter((name) => !seriesCache.value[name]?.length)
    if (missing.length) {
      throw new Error(`缺少历史行情：${missing.join('、')}`)
    }

    const aligned = alignPrices(
      names.map((name) => ({
        name,
        points: slicePointsByDays(seriesCache.value[name], rangeDays.value),
      })),
      MIN_COMMON_DATES,
    )
    if (!aligned) {
      throw new Error('所选资产共同交易日不足，暂无法进行组合模拟')
    }

    const computedResult = computePortfolio(
      aligned,
      selected.value.map((item) => ({ name: item.name, weight: item.weight })),
      benchmark.value,
    )
    if (!computedResult) {
      throw new Error('组合计算失败，请检查权重与历史数据')
    }
    result.value = computedResult
    alignedSnapshot.value = aligned
    chartRange.value = range.value
  } catch (error) {
    generateError.value = error instanceof Error ? error.message : '组合分析生成失败'
  } finally {
    generating.value = false
  }
}

/* ---------- 配置环形图 ---------- */

const donutRadius = 70
const donutCircumference = 2 * Math.PI * donutRadius

const donutSegments = computed(() => {
  let accumulated = 0
  return selected.value.map((item, index) => {
    const fraction = Math.max(0, Math.min(1, item.weight / 100))
    const segment = {
      name: item.name,
      color: assetColor(index),
      dash: `${fraction * donutCircumference} ${donutCircumference}`,
      offset: -accumulated * donutCircumference,
      percent: item.weight,
    }
    accumulated += fraction
    return segment
  })
})

/* ---------- 组合累计收益曲线 ---------- */

const CHART_W = 1000
const CHART_H = 360
const PAD = { left: 64, right: 24, top: 24, bottom: 40 }
const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

const chartData = computed(() => {
  const data = result.value
  if (!data) {
    return null
  }
  let start = 0
  if (chartRange.value !== 'all') {
    const days = RANGES.find((item) => item.key === chartRange.value)?.days ?? 366
    const lastDate = Date.parse(data.dates[data.dates.length - 1])
    const cutoff = lastDate - days * 24 * 60 * 60 * 1000
    const index = data.dates.findIndex((date) => Date.parse(date) >= cutoff)
    start = index <= 0 ? 0 : index
  }
  const dates = data.dates.slice(start)
  const base = data.values[start] || 1
  const portfolio = data.values.slice(start).map((value) => value / base)
  const benchmarkValues = data.benchmarkValues
    ? data.benchmarkValues.slice(start).map((value) => value / (data.benchmarkValues as number[])[start])
    : null
  return { dates, portfolio, benchmark: benchmarkValues }
})

const priceChart = computed(() => {
  const data = chartData.value
  if (!data || data.dates.length < 2) {
    return null
  }
  const allValues = [...data.portfolio, ...(data.benchmark ?? [])]
  const rawMin = Math.min(...allValues, 1)
  const rawMax = Math.max(...allValues, 1)
  const span = rawMax - rawMin || 0.02
  const min = rawMin - span * 0.08
  const max = rawMax + span * 0.08

  const xFor = (index: number) =>
    PAD.left + (index / (data.dates.length - 1)) * plotWidth
  const yFor = (value: number) =>
    PAD.top + (1 - (value - min) / (max - min)) * plotHeight

  const buildPath = (values: number[]): string =>
    values
      .map(
        (value, index) =>
          `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(value).toFixed(1)}`,
      )
      .join(' ')

  const yTicks = Array.from({ length: 4 }, (_, index) => {
    const value = min + ((max - min) * index) / 3
    return { y: yFor(value), text: `${((value - 1) * 100).toFixed(1)}%` }
  })

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const index = Math.round((data.dates.length - 1) * ratio)
    return { x: xFor(index), text: data.dates[index] }
  })

  return {
    ...data,
    xFor,
    yFor,
    portfolioPath: buildPath(data.portfolio),
    benchmarkPath: data.benchmark ? buildPath(data.benchmark) : '',
    zeroY: yFor(1),
    yTicks,
    xTicks,
  }
})

const hoverIndex = ref<number | null>(null)

function handleMove(event: MouseEvent): void {
  const target = event.currentTarget as SVGElement
  const rect = target.getBoundingClientRect()
  const chart = priceChart.value
  if (!rect.width || !chart) {
    return
  }
  const ratio = (event.clientX - rect.left) / rect.width
  const index = Math.round(
    ((ratio * CHART_W - PAD.left) / plotWidth) * (chart.dates.length - 1),
  )
  hoverIndex.value = Math.min(Math.max(index, 0), chart.dates.length - 1)
}

function clearHover(): void {
  hoverIndex.value = null
}

const hoverPoint = computed(() => {
  const chart = priceChart.value
  const index = hoverIndex.value
  if (!chart || index === null || !chart.dates[index]) {
    return null
  }
  return {
    date: chart.dates[index],
    portfolio: chart.portfolio[index],
    benchmark: chart.benchmark ? chart.benchmark[index] : null,
    x: chart.xFor(index),
    y: chart.yFor(chart.portfolio[index]),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(chart.portfolio[index]) / CHART_H) * 100,
  }
})

/* ---------- 结果辅助分析 ---------- */

const assetStats = computed(() => {
  const aligned = alignedSnapshot.value
  const data = result.value
  if (!aligned || !data) {
    return []
  }
  return assetPerformance(aligned, data.weights)
})

const correlationNames = computed(() => result.value?.weights.map((item) => item.name) ?? [])

const correlationMatrix = computed(() => {
  const aligned = alignedSnapshot.value
  const names = correlationNames.value
  if (!aligned || names.length < 2) {
    return []
  }
  return portfolioCorrelation(aligned, names)
})

function corrColor(value: number): string {
  if (!Number.isFinite(value)) {
    return 'transparent'
  }
  const alpha = 0.1 + Math.abs(value) * 0.62
  if (Math.abs(value) < 0.08) {
    return isDark.value ? 'rgba(140,140,140,0.16)' : 'rgba(120,120,120,0.12)'
  }
  if (value > 0) {
    return isDark.value ? `rgba(170,133,255,${alpha})` : `rgba(134,85,232,${alpha})`
  }
  return isDark.value ? `rgba(0,229,195,${alpha})` : `rgba(0,143,149,${alpha})`
}

function corrText(value: number): string {
  return Number.isFinite(value) ? value.toFixed(2) : '--'
}

const scatter = computed(() => {
  const aligned = alignedSnapshot.value
  const data = result.value
  if (!aligned || !data) {
    return null
  }
  const stats = assetStats.value
  type ScatterPoint = {
    name: string
    x: number
    y: number
    color: string
    kind: 'asset' | 'benchmark' | 'portfolio'
  }
  const points: ScatterPoint[] = stats
    .filter((item) => item.annualizedVolatility !== null)
    .map((item, index) => ({
      name: item.name,
      x: item.annualizedVolatility as number,
      y: item.cumulativeReturn,
      color: assetColor(index),
      kind: 'asset',
    }))

  const benchmarkValues = data.benchmarkValues
  if (benchmarkValues && benchmarkValues.length > 1) {
    const benchmarkReturns: number[] = []
    for (let index = 1; index < benchmarkValues.length; index += 1) {
      const previous = benchmarkValues[index - 1]
      if (previous !== 0) {
        benchmarkReturns.push(benchmarkValues[index] / previous - 1)
      }
    }
    if (benchmarkReturns.length > 1) {
      const mean = benchmarkReturns.reduce((sum, item) => sum + item, 0) / benchmarkReturns.length
      const variance =
        benchmarkReturns.reduce((sum, item) => sum + (item - mean) ** 2, 0) /
        (benchmarkReturns.length - 1)
      points.push({
        name: `${benchmark.value}（基准）`,
        x: Math.sqrt(variance) * Math.sqrt(252),
        y: data.benchmarkReturn ?? 0,
        color: 'var(--teal)',
        kind: 'benchmark',
      })
    }
  }

  if (data.annualizedVolatility !== null) {
    points.push({
      name: '组合',
      x: data.annualizedVolatility,
      y: data.cumulativeReturn,
      color: 'var(--purple)',
      kind: 'portfolio',
    })
  }

  if (!points.length) {
    return null
  }
  const xs = points.map((point) => point.x)
  const ys = points.map((point) => point.y)
  const xMin = Math.min(...xs, 0)
  const xMax = Math.max(...xs, 0.01)
  const yMin = Math.min(...ys, 0)
  const yMax = Math.max(...ys, 0.01)
  const xSpan = xMax - xMin || 0.01
  const ySpan = yMax - yMin || 0.01

  const W = 420
  const H = 260
  const pad = { left: 48, right: 18, top: 18, bottom: 34 }
  const pw = W - pad.left - pad.right
  const ph = H - pad.top - pad.bottom
  const xFor = (value: number) => pad.left + ((value - xMin + xSpan * 0.06) / (xSpan * 1.12)) * pw
  const yFor = (value: number) => pad.top + (1 - (value - yMin + ySpan * 0.08) / (ySpan * 1.16)) * ph

  return {
    points: points.map((point) => ({ ...point, cx: xFor(point.x), cy: yFor(point.y) })),
    zeroY: yFor(0),
    pad,
    W,
    H,
    xTicks: [0, 0.5, 1].map((ratio) => {
      const value = xMin + xSpan * ratio
      return { x: xFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
    yTicks: [0, 0.5, 1].map((ratio) => {
      const value = yMin + ySpan * ratio
      return { y: yFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
  }
})

function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '--'
  }
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

/** 波动率等非方向性指标不带正负号 */
function formatRatio(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '--'
  }
  return `${(value * 100).toFixed(digits)}%`
}

function toneOf(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return 'is-flat'
  }
  return value > 0 ? 'is-up' : value < 0 ? 'is-down' : 'is-flat'
}

const groups = computed(() => {
  const map = new Map<string, MarketAsset[]>()
  for (const asset of assets.value) {
    const list = map.get(asset.category) ?? []
    list.push(asset)
    map.set(asset.category, list)
  }
  return [...map.entries()].map(([category, items]) => ({
    category,
    items: [...items].sort((left, right) => (left.name < right.name ? -1 : 1)),
  }))
})
</script>

<template>
  <div class="portfolio">
    <header class="portfolio__head">
      <div>
        <p class="eyebrow">Portfolio Research</p>
        <h1 class="portfolio__title">投资组合</h1>
        <p class="portfolio__subtitle">
          基于真实历史价格序列的假设性资产配置研究，不提供真实交易、自动投资建议或未来收益预测。
        </p>
      </div>
      <span class="portfolio__badge">历史模拟 · 前端派生</span>
    </header>

    <div v-if="loadError" class="portfolio__error">
      <p>{{ loadError }}</p>
      <button type="button" class="link-button" @click="load">重新加载</button>
    </div>

    <div v-if="loading" class="portfolio__loading">资产清单加载中</div>

    <template v-else>
      <div class="portfolio__body">
        <section class="builder">
          <div class="builder__head">
            <div>
              <h2 class="builder__title">组合构建</h2>
              <p class="builder__hint">
                选择 {{ MIN_PORTFOLIO_ASSETS }}–{{ MAX_PORTFOLIO_ASSETS }} 个价格类资产，权重合计必须为 100%。
                国债收益率与外汇序列不参与模拟。
              </p>
            </div>
          </div>

          <div class="builder__add">
            <el-select
              v-model="pendingName"
              class="builder__select"
              filterable
              clearable
              placeholder="搜索并添加资产"
              @change="onAddAsset"
            >
              <el-option-group
                v-for="group in eligibleGroups"
                :key="group.category"
                :label="group.category"
              >
                <el-option
                  v-for="asset in group.items"
                  :key="asset.name"
                  :label="asset.name"
                  :value="asset.name"
                  :disabled="selectedNames.includes(asset.name)"
                />
              </el-option-group>
            </el-select>
            <span class="builder__add-hint">
              可选 {{ eligibleCount }} 项价格类资产 · 已选 {{ selected.length }}/{{ MAX_PORTFOLIO_ASSETS }}
            </span>
          </div>

          <ul class="weight-list">
            <li v-for="(item, index) in selected" :key="item.name" class="weight-row">
              <span class="weight-row__dot" :style="{ background: assetColor(index) }"></span>
              <span class="weight-row__name" :title="item.name">{{ item.name }}</span>
              <el-input-number
                v-model="item.weight"
                class="weight-row__input"
                :min="0"
                :max="100"
                :step="1"
                :precision="2"
                size="small"
                controls-position="right"
              />
              <el-slider
                v-model="item.weight"
                class="weight-row__slider"
                :min="0"
                :max="100"
                :step="1"
                :show-tooltip="false"
              />
              <button type="button" class="weight-row__remove" @click="removeAsset(item.name)">
                移除
              </button>
            </li>
            <li v-if="!selected.length" class="weight-list__empty">
              尚未选择资产，请从上方下拉框添加。
            </li>
          </ul>

          <div class="builder__total" :class="totalValid ? 'builder__total--valid' : 'builder__total--invalid'">
            <span>权重合计</span>
            <b>{{ totalWeight.toFixed(2) }}%</b>
            <span>{{ validation.message }}</span>
          </div>

          <div class="builder__actions">
            <el-button size="small" :disabled="!selected.length" @click="equalize">等权分配</el-button>
            <el-button size="small" :disabled="!selected.length" @click="clearAll">清空</el-button>
          </div>

          <div class="builder__settings">
            <label class="builder__field">
              <span>分析时间范围</span>
              <el-select v-model="range" size="small" class="builder__field-control">
                <el-option v-for="item in RANGES" :key="item.key" :label="item.label" :value="item.key" />
              </el-select>
            </label>
            <label class="builder__field">
              <span>比较基准</span>
              <el-select v-model="benchmark" size="small" class="builder__field-control">
                <el-option v-for="name in BENCHMARK_OPTIONS" :key="name" :label="name" :value="name" />
              </el-select>
            </label>
            <el-button
              type="primary"
              class="builder__generate"
              :disabled="!totalValid || generating"
              :loading="generating"
              @click="generate"
            >
              生成分析
            </el-button>
          </div>

          <p v-if="generateError" class="builder__error">{{ generateError }}</p>

          <p class="builder__note">
            计算口径：固定目标权重、日度再平衡、暂不考虑交易成本的历史模拟；
            组合日收益 r(p,t) = Σ w(i) × r(i,t)，累计收益 Π(1 + r(p,t)) − 1。
            这不是买入后长期持有不调仓的组合。
          </p>
        </section>

        <aside class="allocation">
          <div class="allocation__head">
            <h2 class="allocation__title">资产配置</h2>
            <span class="data-hint">实时联动权重设置</span>
          </div>

          <div class="allocation__chart">
            <svg viewBox="0 0 200 200" class="donut" role="img" aria-label="资产配置环形图">
              <circle cx="100" cy="100" :r="donutRadius" class="donut__track" />
              <circle
                v-for="segment in donutSegments"
                :key="segment.name"
                cx="100"
                cy="100"
                :r="donutRadius"
                class="donut__segment"
                :stroke="segment.color"
                :stroke-dasharray="segment.dash"
                :stroke-dashoffset="segment.offset"
              />
              <text x="100" y="94" class="donut__value" text-anchor="middle">
                {{ selected.length }}
              </text>
              <text x="100" y="118" class="donut__label" text-anchor="middle">项资产</text>
            </svg>
          </div>

          <ul class="allocation__legend">
            <li v-for="(item, index) in selected" :key="item.name" class="allocation__legend-row">
              <span class="allocation__dot" :style="{ background: assetColor(index) }"></span>
              <span class="allocation__name">{{ item.name }}</span>
              <span class="allocation__percent">{{ item.weight.toFixed(1) }}%</span>
            </li>
            <li v-if="!selected.length" class="allocation__empty">暂无配置</li>
          </ul>

          <p class="allocation__note">
            颜色仅用于区分不同资产，不代表涨跌方向或风险等级。组合尚未生成前不展示任何收益结果。
          </p>
        </aside>
      </div>

      <section v-if="result && priceChart" class="results">
        <div class="results__head">
          <div>
            <p class="eyebrow">Simulation Result</p>
            <h2 class="section-title">组合模拟结果</h2>
            <p class="results__meta">
              {{ result.startDate }} ~ {{ result.endDate }} · {{ result.tradingDays }} 个共同交易日 ·
              基准 {{ benchmark }}
            </p>
          </div>
          <span class="results__tag">固定权重 · 日度再平衡 · 无交易成本</span>
        </div>

        <div class="metrics">
          <div class="metric">
            <span class="metric__label">累计收益率</span>
            <span class="metric__value" :class="toneOf(result.cumulativeReturn)">
              {{ formatPercent(result.cumulativeReturn) }}
            </span>
            <span class="metric__hint">
              基准 {{ formatPercent(result.benchmarkReturn) }}
            </span>
          </div>
          <div class="metric">
            <span class="metric__label">年化波动率</span>
            <span class="metric__value">{{ formatRatio(result.annualizedVolatility) }}</span>
            <span class="metric__hint">组合日收益标准差 × √252</span>
          </div>
          <div class="metric">
            <span class="metric__label">最大回撤</span>
            <span class="metric__value" :class="toneOf(result.maxDrawdown)">
              {{ formatPercent(result.maxDrawdown, 1) }}
            </span>
            <span class="metric__hint">
              {{ result.maxDrawdownPeakDate || '--' }} → {{ result.maxDrawdownTroughDate || '--' }}
            </span>
          </div>
        </div>

        <div class="chart-panel">
          <div class="chart-panel__head">
            <div class="chart-panel__legend">
              <span class="chart-panel__legend-item">
                <i class="chart-panel__line chart-panel__line--portfolio"></i>组合
              </span>
              <span v-if="priceChart.benchmark" class="chart-panel__legend-item">
                <i class="chart-panel__line chart-panel__line--benchmark"></i>基准 {{ benchmark }}
              </span>
            </div>
            <div class="chart-panel__ranges">
              <button
                v-for="item in RANGES"
                :key="item.key"
                type="button"
                class="range-button"
                :class="{ 'range-button--active': chartRange === item.key }"
                @click="chartRange = item.key; clearHover()"
              >
                {{ item.label }}
              </button>
            </div>
          </div>

          <div class="chart-panel__chart">
            <svg
              :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
              class="result-chart"
              role="img"
              aria-label="组合与基准累计收益曲线"
              @mousemove="handleMove"
              @mouseleave="clearHover"
            >
              <line
                v-for="(tick, index) in priceChart.yTicks"
                :key="`gy-${index}`"
                :x1="PAD.left"
                :x2="CHART_W - PAD.right"
                :y1="tick.y"
                :y2="tick.y"
                class="result-chart__grid"
              />
              <text
                v-for="(tick, index) in priceChart.yTicks"
                :key="`ty-${index}`"
                :x="PAD.left - 10"
                :y="tick.y + 4"
                class="result-chart__tick"
                text-anchor="end"
              >
                {{ tick.text }}
              </text>
              <text
                v-for="(tick, index) in priceChart.xTicks"
                :key="`tx-${index}`"
                :x="tick.x"
                :y="CHART_H - 12"
                class="result-chart__tick"
                :text-anchor="index === 0 ? 'start' : index === priceChart.xTicks.length - 1 ? 'end' : 'middle'"
              >
                {{ tick.text }}
              </text>

              <line
                :x1="PAD.left"
                :x2="CHART_W - PAD.right"
                :y1="priceChart.zeroY"
                :y2="priceChart.zeroY"
                class="result-chart__zero"
              />

              <path
                v-if="priceChart.benchmarkPath"
                :d="priceChart.benchmarkPath"
                class="result-chart__line result-chart__line--benchmark"
              />
              <path
                :d="priceChart.portfolioPath"
                class="result-chart__line result-chart__line--portfolio"
              />

              <line
                v-if="hoverPoint"
                :x1="hoverPoint.x"
                :x2="hoverPoint.x"
                :y1="PAD.top"
                :y2="CHART_H - PAD.bottom"
                class="result-chart__crosshair"
              />
              <circle
                v-if="hoverPoint"
                :cx="hoverPoint.x"
                :cy="hoverPoint.y"
                r="4.5"
                class="result-chart__dot"
              />
            </svg>

            <div
              v-if="hoverPoint"
              class="result-chart__tooltip"
              :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }"
            >
              <span class="result-chart__tooltip-date">{{ hoverPoint.date }}</span>
              <span class="result-chart__tooltip-row">
                组合 {{ formatPercent(hoverPoint.portfolio - 1) }}
              </span>
              <span v-if="hoverPoint.benchmark !== null" class="result-chart__tooltip-row">
                基准 {{ formatPercent(hoverPoint.benchmark - 1) }}
              </span>
            </div>
          </div>
        </div>

        <div class="aux">
          <section class="aux-panel">
            <h3 class="aux-panel__title">组合内资产表现</h3>
            <div class="aux-table">
              <div class="aux-table__head">
                <span>资产</span>
                <span>权重</span>
                <span>区间累计收益</span>
                <span>年化波动率</span>
              </div>
              <div v-for="(item, index) in assetStats" :key="item.name" class="aux-table__row">
                <span class="aux-table__name">
                  <i class="allocation__dot" :style="{ background: assetColor(index) }"></i>
                  {{ item.name }}
                </span>
                <span>{{ item.weight.toFixed(1) }}%</span>
                <span :class="toneOf(item.cumulativeReturn)">{{ formatPercent(item.cumulativeReturn) }}</span>
                <span>{{ formatRatio(item.annualizedVolatility) }}</span>
              </div>
            </div>
            <p class="aux-panel__note">
              区间累计收益为各资产价格序列在共同交易日内的涨跌幅；指数为价格指数，不含分红。
            </p>
          </section>

          <section class="aux-panel">
            <h3 class="aux-panel__title">组合内部相关性</h3>
            <div
              v-if="correlationMatrix.length"
              class="corr-grid"
              :style="{ gridTemplateColumns: `repeat(${correlationNames.length}, minmax(0, 1fr))` }"
            >
              <span
                v-for="(name, index) in correlationNames"
                :key="`h-${name}`"
                class="corr-grid__head"
                :title="name"
              >
                {{ index + 1 }}
              </span>
              <template v-for="(row, rowIndex) in correlationMatrix" :key="`r-${rowIndex}`">
                <button
                  v-for="(value, colIndex) in row"
                  :key="`c-${rowIndex}-${colIndex}`"
                  type="button"
                  class="corr-grid__cell"
                  :class="{ 'corr-grid__cell--strong': Math.abs(value) >= 0.62 }"
                  :style="{
                    background: rowIndex === colIndex ? 'var(--bg-panel-2)' : corrColor(value),
                  }"
                  :title="`${correlationNames[rowIndex]} × ${correlationNames[colIndex]}`"
                >
                  {{ rowIndex === colIndex ? '1' : corrText(value) }}
                </button>
              </template>
            </div>
            <ol v-if="correlationNames.length" class="corr-index">
              <li v-for="(name, index) in correlationNames" :key="`idx-${name}`">
                {{ index + 1 }}. {{ name }}
              </li>
            </ol>
            <p class="aux-panel__note">
              颜色语义与关联研究一致：青绿 = 负相关，紫色 = 正相关；基于组合共同交易日日收益。
            </p>
          </section>
        </div>

        <section class="scatter-panel">
          <div class="scatter-panel__head">
            <h3 class="aux-panel__title">风险收益比较</h3>
            <span class="data-hint">横轴：年化波动率 · 纵轴：区间累计收益</span>
          </div>
          <div v-if="scatter" class="scatter">
            <svg :viewBox="`0 0 ${scatter.W} ${scatter.H}`" class="scatter__svg" role="img" aria-label="组合与资产风险收益散点">
              <line
                v-for="(tick, index) in scatter.yTicks"
                :key="`sy-${index}`"
                :x1="scatter.pad.left"
                :x2="scatter.W - scatter.pad.right"
                :y1="tick.y"
                :y2="tick.y"
                class="scatter__grid"
              />
              <text
                v-for="(tick, index) in scatter.yTicks"
                :key="`syt-${index}`"
                :x="scatter.pad.left - 8"
                :y="tick.y + 4"
                class="scatter__tick"
                text-anchor="end"
              >
                {{ tick.text }}
              </text>
              <text
                v-for="(tick, index) in scatter.xTicks"
                :key="`sxt-${index}`"
                :x="tick.x"
                :y="scatter.H - 12"
                class="scatter__tick"
                text-anchor="middle"
              >
                {{ tick.text }}
              </text>
              <line
                :x1="scatter.pad.left"
                :x2="scatter.W - scatter.pad.right"
                :y1="scatter.zeroY"
                :y2="scatter.zeroY"
                class="scatter__zero"
              />
              <g v-for="point in scatter.points" :key="`sp-${point.name}`">
                <circle
                  :cx="point.cx"
                  :cy="point.cy"
                  :r="point.kind === 'portfolio' ? 6.5 : 4.5"
                  :fill="point.color"
                  class="scatter__dot"
                >
                  <title>{{ point.name }}：年化波动 {{ (point.x * 100).toFixed(1) }}%，累计收益 {{ (point.y * 100).toFixed(1) }}%</title>
                </circle>
                <text
                  :x="point.cx + 8"
                  :y="point.cy - 6"
                  class="scatter__label"
                  :class="{ 'scatter__label--strong': point.kind !== 'asset' }"
                >
                  {{ point.name }}
                </text>
              </g>
            </svg>
          </div>
          <p class="aux-panel__note">
            仅使用真实收益序列与实际权重计算；不包含有效前沿、最优配置或随机组合边界。
          </p>
        </section>
      </section>

      <section v-else class="placeholder">
        <h2 class="placeholder__title">尚未生成组合分析</h2>
        <p class="placeholder__text">
          完成左侧资产与权重设置后点击「生成分析」。只有通过权重校验且历史数据对齐成功时，
          才会展示累计收益率、年化波动率与最大回撤，不预填任何模拟数值。
        </p>
      </section>

      <section class="coverage">
        <div class="coverage__head">
          <div>
            <p class="eyebrow">Data Coverage</p>
            <h2 class="coverage__title">资产可参与性核验</h2>
            <p class="coverage__note">
              当前行情库共 {{ assets.length }} 项资产（{{ priceCount }} 条价格序列、{{ yieldCount }} 条收益率序列），
              其中 {{ eligibleCount }} 项价格类资产可参与基础模拟。收益率、外汇与口径不明序列禁止加入组合。
            </p>
          </div>
          <span class="coverage__badge">{{ eligibleCount }} 项可模拟</span>
        </div>

        <div class="coverage__groups">
          <div v-for="group in groups" :key="group.category" class="coverage-group">
            <h3 class="coverage-group__title">
              {{ group.category }}
              <span class="coverage-group__count">{{ group.items.length }}</span>
            </h3>
            <ul class="coverage-list">
              <li
                v-for="asset in group.items"
                :key="asset.name"
                class="coverage-list__row"
                :class="{ 'coverage-list__row--disabled': !assetEligibility(asset).eligible }"
              >
                <span class="coverage-list__name" :title="asset.name">{{ asset.name }}</span>
                <span class="coverage-list__range">{{ asset.start_date }} ~ {{ asset.end_date }}</span>
                <span
                  class="coverage-list__tag"
                  :class="assetEligibility(asset).eligible ? 'coverage-list__tag--ok' : 'coverage-list__tag--no'"
                >
                  {{ assetEligibility(asset).eligible ? '可模拟' : '不参与' }}
                </span>
                <span class="coverage-list__reason">
                  {{ assetEligibility(asset).eligible ? assetEligibility(asset).caveat : assetEligibility(asset).reason }}
                </span>
              </li>
            </ul>
          </div>
        </div>

        <p class="coverage__foot">
          指数为价格指数模拟，不含分红且不能直接交易该指数；商品期货序列的连续合约、换月与复权口径尚未核验；
          跨币种资产仅按各自本币价格计算，未做汇率换算，结果不代表统一货币计价的实际投资收益。
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.portfolio {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.portfolio__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.portfolio__title {
  margin: 6px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.portfolio__subtitle {
  margin: 8px 0 0;
  max-width: 720px;
  font-size: var(--fs-body);
  color: var(--text-secondary);
}

.portfolio__badge {
  padding: 6px 14px;
  border: 1px solid var(--gold);
  border-radius: 999px;
  color: var(--gold);
  font-size: var(--fs-aux);
  font-weight: 600;
  white-space: nowrap;
}

.portfolio__error {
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

.portfolio__error p {
  margin: 0;
}

.portfolio__loading {
  padding: 40px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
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

.portfolio__body {
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(300px, 1fr);
  gap: 20px;
  align-items: start;
}

.builder,
.allocation,
.results,
.placeholder,
.coverage {
  padding: 22px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.builder__title,
.allocation__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.builder__hint {
  margin: 6px 0 0;
  max-width: 720px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.builder__add {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  margin: 16px 0 12px;
}

.builder__select {
  width: 260px;
}

.builder__add-hint {
  font-size: 12px;
  color: var(--text-muted);
}

.weight-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.weight-row {
  display: grid;
  grid-template-columns: 12px minmax(0, 150px) 96px minmax(80px, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.weight-row__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.weight-row__name {
  font-size: var(--fs-small);
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.weight-row__input {
  width: 96px;
}

.weight-row__slider {
  min-width: 60px;
}

.weight-row__remove {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-muted);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
}

.weight-row__remove:hover {
  color: var(--up);
}

.weight-list__empty {
  padding: 14px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.builder__total {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 14px;
  margin-top: 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  font-size: var(--fs-small);
  color: var(--text-secondary);
}

.builder__total b {
  font-size: var(--fs-h2);
  color: var(--text-primary);
}

.builder__total--valid {
  border-color: var(--select-teal-border);
  background: var(--select-teal-bg);
}

.builder__total--invalid {
  border-color: var(--orange);
  background: var(--orange-soft);
}

.builder__total--invalid b {
  color: var(--orange);
}

.builder__actions {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}

.builder__settings {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 14px 18px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.builder__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.builder__field-control {
  width: 150px;
}

.builder__generate {
  margin-left: auto;
}

.builder__error {
  margin: 12px 0 0;
  padding: 8px 12px;
  border-left: 2px solid var(--up);
  background: var(--up-soft);
  font-size: var(--fs-small);
  color: var(--text-primary);
}

.builder__note {
  margin: 14px 0 0;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.7;
  color: var(--text-muted);
}

.allocation {
  position: sticky;
  top: 96px;
}

.allocation__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.allocation__chart {
  display: flex;
  justify-content: center;
  padding: 10px 0;
}

.donut {
  width: 210px;
  height: 210px;
  transform: rotate(-90deg);
}

.donut__track {
  fill: none;
  stroke: var(--bg-panel-2);
  stroke-width: 26;
}

.donut__segment {
  fill: none;
  stroke-width: 26;
  transition: stroke-dasharray 0.3s ease, stroke-dashoffset 0.3s ease;
}

.donut__value,
.donut__label {
  transform: rotate(90deg);
  transform-origin: 100px 100px;
  fill: var(--text-primary);
}

.donut__value {
  font-size: 30px;
  font-weight: 700;
}

.donut__label {
  font-size: 13px;
  fill: var(--text-muted);
}

.allocation__legend {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.allocation__legend-row {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  padding: 6px 2px;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
}

.allocation__legend-row:last-child {
  border-bottom: 0;
}

.allocation__dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
}

.allocation__name {
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation__percent {
  font-weight: 600;
  color: var(--text-primary);
}

.allocation__empty {
  padding: 10px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.allocation__note {
  margin: 12px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.results {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.results__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
}

.results__meta {
  margin: 6px 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.results__tag {
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 12px;
  color: var(--text-muted);
}

.metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.metric__label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.metric__value {
  font-size: var(--fs-metric);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.15;
  color: var(--text-primary);
}

.metric__hint {
  font-size: 12px;
  color: var(--text-muted);
}

.chart-panel {
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.chart-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.chart-panel__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.chart-panel__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.chart-panel__line {
  width: 18px;
  height: 0;
  border-top: 2px solid var(--purple);
}

.chart-panel__line--benchmark {
  border-top-color: var(--teal);
}

.chart-panel__ranges {
  display: inline-flex;
}

.range-button {
  padding: 5px 12px;
  border: 1px solid var(--border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-aux);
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

.chart-panel__chart {
  position: relative;
}

.result-chart {
  display: block;
  width: 100%;
  height: auto;
}

.result-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.result-chart__tick {
  fill: var(--chart-axis);
  font-size: 14px;
}

.result-chart__zero {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.result-chart__line {
  fill: none;
  stroke-width: 2.2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.result-chart__line--portfolio {
  stroke: var(--purple);
}

.result-chart__line--benchmark {
  stroke: var(--teal);
  stroke-width: 1.8;
  stroke-dasharray: 5 3;
}

.result-chart__crosshair {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.result-chart__dot {
  fill: var(--purple);
  stroke: var(--bg-panel-2);
  stroke-width: 2;
}

.result-chart__tooltip {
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

.result-chart__tooltip-date {
  color: var(--chart-tooltip-muted);
}

.result-chart__tooltip-row {
  font-size: 12px;
}

.aux {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 18px;
}

.aux-panel {
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.aux-panel__title {
  margin: 0 0 12px;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.aux-table__head,
.aux-table__row {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) 64px 110px 96px;
  gap: 10px;
  align-items: center;
  padding: 7px 0;
  font-size: var(--fs-small);
}

.aux-table__head {
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-muted);
}

.aux-table__row {
  border-bottom: 1px solid var(--border);
  color: var(--text-secondary);
}

.aux-table__row:last-child {
  border-bottom: 0;
}

.aux-table__name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aux-panel__note {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-muted);
}

.corr-grid {
  display: grid;
  gap: 3px;
}

.corr-grid__head {
  padding-bottom: 4px;
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
}

.corr-grid__cell {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 38px;
  border: 1px solid transparent;
  border-radius: 4px;
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
  cursor: default;
}

.corr-grid__cell--strong {
  color: var(--on-strong);
}

.corr-index {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 14px;
  margin: 10px 0 0;
  padding-left: 16px;
  font-size: 12px;
  color: var(--text-muted);
}

.scatter-panel {
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.scatter-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.scatter {
  max-width: 640px;
}

.scatter__svg {
  display: block;
  width: 100%;
  height: auto;
}

.scatter__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.scatter__tick {
  fill: var(--chart-axis);
  font-size: 12px;
}

.scatter__zero {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.scatter__dot {
  stroke: var(--bg-panel-2);
  stroke-width: 1.5;
}

.scatter__label {
  fill: var(--text-muted);
  font-size: 11px;
}

.scatter__label--strong {
  fill: var(--text-primary);
  font-weight: 600;
}

.placeholder {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.placeholder__title {
  margin: 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.placeholder__text {
  margin: 0;
  max-width: 760px;
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--text-secondary);
}

.coverage {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.coverage__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
}

.coverage__title {
  margin: 6px 0 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.coverage__note {
  margin: 8px 0 0;
  max-width: 760px;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-muted);
}

.coverage__badge {
  padding: 5px 12px;
  border: 1px solid var(--select-teal-border);
  border-radius: 999px;
  color: var(--select-teal-text);
  background: var(--select-teal-bg);
  font-size: var(--fs-aux);
  font-weight: 600;
  white-space: nowrap;
}

.coverage__groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 20px;
}

.coverage-group__title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.coverage-group__count {
  font-size: var(--fs-aux);
  font-weight: 400;
  color: var(--text-muted);
}

.coverage-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.coverage-list__row {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) auto 46px;
  gap: 8px;
  align-items: center;
  padding: 7px 0;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.coverage-list__row--disabled {
  opacity: 0.72;
}

.coverage-list__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-primary);
}

.coverage-list__range {
  color: var(--text-muted);
  white-space: nowrap;
}

.coverage-list__tag {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  text-align: center;
  white-space: nowrap;
}

.coverage-list__tag--ok {
  background: var(--select-teal-bg);
  color: var(--select-teal-text);
}

.coverage-list__tag--no {
  background: var(--bg-hover);
  color: var(--text-muted);
}

.coverage-list__reason {
  grid-column: 1 / -1;
  font-size: 11px;
  line-height: 1.5;
  color: var(--text-faint);
}

.coverage__foot {
  margin: 0;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.7;
  color: var(--text-muted);
}

@media (max-width: 1180px) {
  .portfolio__body {
    grid-template-columns: minmax(0, 1fr);
  }

  .allocation {
    position: static;
  }

  .aux {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 760px) {
  .metrics {
    grid-template-columns: minmax(0, 1fr);
  }

  .weight-row {
    grid-template-columns: 12px minmax(0, 1fr) 96px auto;
  }

  .weight-row__slider {
    grid-column: 1 / -1;
  }

  .builder__generate {
    margin-left: 0;
  }
}
</style>
