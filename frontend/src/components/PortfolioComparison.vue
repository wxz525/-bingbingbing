<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { getMarketSeries } from '@/api/market'
import { validPoints, type Point } from '@/utils/marketOverview'
import {
  MIN_COMMON_DATES,
  alignPrices,
  computePortfolio,
  slicePointsByDays,
  type AlignedPrices,
  type PortfolioResult,
} from '@/utils/portfolio'
import {
  PLAN_RANGES,
  analysisWeights,
  validateAllocation,
  weightOf,
  type PlanRange,
  type PortfolioPlan,
} from '@/utils/portfolioPlans'

const props = defineProps<{ plans: PortfolioPlan[] }>()
const emit = defineEmits<{ (e: 'go-workspace'): void }>()

const BENCHMARK_OPTIONS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']

const aId = ref('')
const bId = ref('')
const range = ref<PlanRange>('1y')
const benchmark = ref('沪深300')
const comparing = ref(false)
const errorMessage = ref('')
const seriesCache = ref<Record<string, Point[]>>({})

interface CompareSnapshot {
  aligned: AlignedPrices
  weightsA: { name: string; weight: number }[]
  weightsB: { name: string; weight: number }[]
  benchmark: string
}

const snapshot = ref<CompareSnapshot | null>(null)

const planA = computed(() => props.plans.find((plan) => plan.id === aId.value) ?? null)
const planB = computed(() => props.plans.find((plan) => plan.id === bId.value) ?? null)

const rangeOption = computed(
  () => PLAN_RANGES.find((item) => item.key === range.value) ?? PLAN_RANGES[1],
)

const canCompare = computed(
  () => !!planA.value && !!planB.value && planA.value.id !== planB.value.id,
)

function syncSelection(): void {
  const ids = props.plans.map((plan) => plan.id)
  if (!ids.includes(aId.value)) {
    aId.value = ids[0] ?? ''
  }
  if (!ids.includes(bId.value) || bId.value === aId.value) {
    bId.value = ids.find((id) => id !== aId.value) ?? ''
  }
}

watch(() => props.plans.map((plan) => plan.id), syncSelection, { immediate: true })

watch(aId, () => {
  if (bId.value === aId.value) {
    bId.value = props.plans.find((plan) => plan.id !== aId.value)?.id ?? ''
  }
})

// 方案或基准变化后旧结果不再对应，清空以避免与新选择错配
watch([aId, bId, benchmark], () => {
  snapshot.value = null
  errorMessage.value = ''
})

function ensureSeries(name: string): Promise<void> {
  if (seriesCache.value[name]?.length) {
    return Promise.resolve()
  }
  return getMarketSeries(name)
    .then((series) => {
      if (series) {
        seriesCache.value = { ...seriesCache.value, [name]: validPoints(series.points) }
      }
    })
    .catch(() => {
      // 单个资产失败时保留缺失状态，由开始对比时统一提示
    })
}

async function startCompare(): Promise<void> {
  errorMessage.value = ''
  if (!planA.value || !planB.value) {
    errorMessage.value = '请选择两个已保存的方案'
    return
  }
  if (planA.value.id === planB.value.id) {
    errorMessage.value = '方案A与方案B必须是两个不同的方案'
    return
  }
  const checkA = validateAllocation(planA.value.assets, planA.value.budget)
  if (!checkA.valid) {
    errorMessage.value = `方案A「${planA.value.name}」不可用于对比：${checkA.message}`
    return
  }
  const checkB = validateAllocation(planB.value.assets, planB.value.budget)
  if (!checkB.valid) {
    errorMessage.value = `方案B「${planB.value.name}」不可用于对比：${checkB.message}`
    return
  }

  comparing.value = true
  snapshot.value = null
  try {
    // 全部参与资产 + 基准取共同有效区间，保证两个方案在同一批交易日上比较
    const names = [
      ...new Set([
        ...planA.value.assets.map((asset) => asset.name),
        ...planB.value.assets.map((asset) => asset.name),
        benchmark.value,
      ]),
    ]
    await Promise.all(names.map(ensureSeries))
    const missing = names.filter((name) => !seriesCache.value[name]?.length)
    if (missing.length) {
      throw new Error(`缺少历史行情：${missing.join('、')}`)
    }

    const aligned = alignPrices(
      names.map((name) => ({
        name,
        points: slicePointsByDays(seriesCache.value[name], null),
      })),
      MIN_COMMON_DATES,
    )
    if (!aligned) {
      throw new Error('两个方案与基准的共同交易日不足，暂无法进行对比')
    }

    const weightsA = analysisWeights(planA.value.assets, planA.value.budget)
    const weightsB = analysisWeights(planB.value.assets, planB.value.budget)
    if (!computePortfolio(aligned, weightsA, benchmark.value)) {
      throw new Error('方案A组合计算失败，请检查配置')
    }
    if (!computePortfolio(aligned, weightsB, benchmark.value)) {
      throw new Error('方案B组合计算失败，请检查配置')
    }

    snapshot.value = {
      aligned,
      weightsA,
      weightsB,
      benchmark: benchmark.value,
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '方案对比计算失败'
  } finally {
    comparing.value = false
  }
}

/* ---------- 统一区间切片：切换区间后重新建立起点并重算 ---------- */

const windowed = computed<{ aligned: AlignedPrices; insufficient: boolean } | null>(() => {
  const data = snapshot.value
  if (!data) {
    return null
  }
  const days = rangeOption.value.days
  if (days === null) {
    return { aligned: data.aligned, insufficient: false }
  }
  const dates = data.aligned.dates
  const lastDate = Date.parse(dates[dates.length - 1])
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const found = dates.findIndex((date) => Date.parse(date) >= cutoff)
  const start = found <= 0 ? 0 : found
  if (dates.length - start < MIN_COMMON_DATES) {
    return { aligned: data.aligned, insufficient: true }
  }
  const prices: Record<string, number[]> = {}
  for (const [name, values] of Object.entries(data.aligned.prices)) {
    prices[name] = values.slice(start)
  }
  return { aligned: { dates: dates.slice(start), prices }, insufficient: false }
})

const rangeFallbackNote = computed(() =>
  windowed.value?.insufficient
    ? `所选区间共同交易日不足 ${MIN_COMMON_DATES} 天，已展示全部可用区间`
    : '',
)

const resultA = computed<PortfolioResult | null>(() => {
  const data = windowed.value?.aligned
  const snap = snapshot.value
  if (!data || !snap) {
    return null
  }
  return computePortfolio(data, snap.weightsA, snap.benchmark)
})

const resultB = computed<PortfolioResult | null>(() => {
  const data = windowed.value?.aligned
  const snap = snapshot.value
  if (!data || !snap) {
    return null
  }
  return computePortfolio(data, snap.weightsB, snap.benchmark)
})

/* ---------- 资产颜色：两个方案共用同一套映射 ---------- */

const assetNames = computed(() => {
  const names: string[] = []
  for (const plan of [planA.value, planB.value]) {
    for (const asset of plan?.assets ?? []) {
      if (!names.includes(asset.name)) {
        names.push(asset.name)
      }
    }
  }
  return names
})

const colorMap = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  assetNames.value.forEach((name, index) => {
    map[name] = `var(--asset-${(index % 8) + 1})`
  })
  return map
})

const DONUT_RADIUS = 54
const DONUT_CIRCUMFERENCE = 2 * Math.PI * DONUT_RADIUS

function planSegments(plan: PortfolioPlan | null) {
  if (!plan) {
    return []
  }
  let accumulated = 0
  return plan.assets.map((asset) => {
    const fraction = plan.budget > 0 ? Math.max(0, Math.min(1, asset.amount / plan.budget)) : 0
    const segment = {
      name: asset.name,
      color: colorMap.value[asset.name] ?? 'var(--text-faint)',
      dash: `${fraction * DONUT_CIRCUMFERENCE} ${DONUT_CIRCUMFERENCE}`,
      offset: -accumulated * DONUT_CIRCUMFERENCE,
      percent: weightOf(asset.amount, plan.budget),
    }
    accumulated += fraction
    return segment
  })
}

const segmentsA = computed(() => planSegments(planA.value))
const segmentsB = computed(() => planSegments(planB.value))

/* ---------- 累计收益对比图 ---------- */

const CHART_W = 1000
const CHART_H = 380
const PAD = { left: 68, right: 24, top: 24, bottom: 42 }
const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

const visible = ref({ a: true, b: true, benchmark: true })

interface ChartSeries {
  key: 'a' | 'b' | 'benchmark'
  label: string
  color: string
  values: number[]
  dashed: boolean
}

const chartSeries = computed<ChartSeries[]>(() => {
  const a = resultA.value
  const b = resultB.value
  if (!a || !b) {
    return []
  }
  const series: ChartSeries[] = [
    {
      key: 'a',
      label: `方案A ${planA.value?.name ?? ''}`,
      color: 'var(--purple)',
      values: a.values,
      dashed: false,
    },
    {
      key: 'b',
      label: `方案B ${planB.value?.name ?? ''}`,
      color: 'var(--orange)',
      values: b.values,
      dashed: false,
    },
  ]
  const benchmarkValues = a.benchmarkValues
  if (benchmarkValues && benchmarkValues.length === a.values.length) {
    series.push({
      key: 'benchmark',
      label: `基准 ${snapshot.value?.benchmark ?? benchmark.value}`,
      color: 'var(--text-faint)',
      values: benchmarkValues,
      dashed: true,
    })
  }
  return series
})

const priceChart = computed(() => {
  const series = chartSeries.value
  const dates = resultA.value?.dates ?? []
  if (!series.length || dates.length < 2) {
    return null
  }
  const plotted = series.filter((item) => visible.value[item.key])
  if (!plotted.length) {
    return null
  }
  const allValues = plotted.flatMap((item) => item.values)
  const rawMin = Math.min(...allValues, 1)
  const rawMax = Math.max(...allValues, 1)
  const span = rawMax - rawMin || 0.02
  const min = rawMin - span * 0.08
  const max = rawMax + span * 0.08

  const xFor = (index: number) => PAD.left + (index / (dates.length - 1)) * plotWidth
  const yFor = (value: number) => PAD.top + (1 - (value - min) / (max - min)) * plotHeight

  const buildPath = (values: number[]): string =>
    values
      .map(
        (value, index) =>
          `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(value).toFixed(1)}`,
      )
      .join(' ')

  const yTicks = Array.from({ length: 5 }, (_, index) => {
    const value = min + ((max - min) * index) / 4
    return { y: yFor(value), text: `${((value - 1) * 100).toFixed(1)}%` }
  })

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const index = Math.round((dates.length - 1) * ratio)
    return { x: xFor(index), text: dates[index] }
  })

  return {
    dates,
    lines: series
      .filter((item) => visible.value[item.key])
      .map((item) => ({ ...item, path: buildPath(item.values) })),
    xFor,
    yFor,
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

function toggleSeries(key: ChartSeries['key']): void {
  visible.value = { ...visible.value, [key]: !visible.value[key] }
  clearHover()
}

const hoverPoint = computed(() => {
  const chart = priceChart.value
  const index = hoverIndex.value
  if (!chart || index === null || !chart.dates[index]) {
    return null
  }
  const read = (values: number[] | null | undefined) =>
    values && values.length === chart.dates.length ? values[index] : null
  return {
    date: chart.dates[index],
    a: read(resultA.value?.values),
    b: read(resultB.value?.values),
    benchmark: read(resultA.value?.benchmarkValues),
    x: chart.xFor(index),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(read(resultA.value?.values) ?? 1) / CHART_H) * 100,
  }
})

/* ---------- 指标对比 ---------- */

function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '--'
  }
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(digits)}%`
}

function formatRatio(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '--'
  }
  return `${(value * 100).toFixed(digits)}%`
}

function formatPoints(diff: number): string {
  if (!Number.isFinite(diff)) {
    return '--'
  }
  if (Math.abs(diff) < 0.005) {
    return '0.00 个百分点'
  }
  return `${diff > 0 ? '+' : '−'}${Math.abs(diff).toFixed(2)} 个百分点`
}

const metricRows = computed(() => {
  const a = resultA.value
  const b = resultB.value
  if (!a || !b) {
    return []
  }
  const returnDiff = (b.cumulativeReturn - a.cumulativeReturn) * 100
  const volA = a.annualizedVolatility
  const volB = b.annualizedVolatility
  const volDiff =
    volA === null || volB === null ? Number.NaN : (volB - volA) * 100
  const drawdownDiff = (b.maxDrawdown - a.maxDrawdown) * 100
  return [
    {
      key: 'return',
      label: '累计收益率',
      hint: '区间内组合净值涨跌幅',
      a: formatPercent(a.cumulativeReturn),
      b: formatPercent(b.cumulativeReturn),
      diff: formatPoints(returnDiff),
      diffValue: returnDiff,
    },
    {
      key: 'volatility',
      label: '年化波动率',
      hint: '组合日收益标准差 × √252',
      a: formatRatio(volA),
      b: formatRatio(volB),
      diff: formatPoints(volDiff),
      diffValue: volDiff,
    },
    {
      key: 'drawdown',
      label: '最大回撤',
      hint: '净值相对历史最高值的最大跌幅',
      a: formatPercent(a.maxDrawdown),
      b: formatPercent(b.maxDrawdown),
      diff: formatPoints(drawdownDiff),
      diffValue: drawdownDiff,
    },
  ]
})

/* ---------- 配置差异 ---------- */

const diffRows = computed(() => {
  const a = planA.value
  const b = planB.value
  return assetNames.value.map((name) => {
    const amountA = a?.assets.find((asset) => asset.name === name)?.amount ?? 0
    const amountB = b?.assets.find((asset) => asset.name === name)?.amount ?? 0
    return {
      name,
      color: colorMap.value[name],
      a: weightOf(amountA, a?.budget ?? 0),
      b: weightOf(amountB, b?.budget ?? 0),
    }
  })
})

/* ---------- 结果摘要 ---------- */

const summary = computed(() => {
  const a = resultA.value
  const b = resultB.value
  if (!a || !b) {
    return ''
  }
  const changes = diffRows.value
    .filter((row) => Math.abs(row.b - row.a) >= 0.01)
    .sort((left, right) => Math.abs(right.b - right.a) - Math.abs(left.b - left.a))

  const configText = changes.length
    ? `相比方案A，方案B中${changes
        .slice(0, 2)
        .map(
          (row) =>
            `${row.name}配置比例由 ${row.a.toFixed(1)}% ${
              row.b > row.a ? '提高至' : '降低至'
            } ${row.b.toFixed(1)}%`,
        )
        .join('，')}。`
    : '两个方案的资产配置比例完全一致。'

  const returnDiff = (b.cumulativeReturn - a.cumulativeReturn) * 100
  const returnText =
    Math.abs(returnDiff) < 0.005
      ? '累计收益率基本持平'
      : `累计收益率${returnDiff > 0 ? '提高' : '降低'} ${Math.abs(returnDiff).toFixed(
          2,
        )} 个百分点`

  const volA = a.annualizedVolatility
  const volB = b.annualizedVolatility
  let volText = ''
  if (volA !== null && volB !== null) {
    const volDiff = (volB - volA) * 100
    volText =
      Math.abs(volDiff) < 0.005
        ? '年化波动率基本持平'
        : `年化波动率${volDiff > 0 ? '上升' : '下降'} ${Math.abs(volDiff).toFixed(2)} 个百分点`
  }

  const magnitudeA = Math.abs(a.maxDrawdown) * 100
  const magnitudeB = Math.abs(b.maxDrawdown) * 100
  const drawdownDiff = magnitudeB - magnitudeA
  let drawdownText = ''
  if (magnitudeA === 0 && magnitudeB === 0) {
    drawdownText = '两者在区间内均未出现回撤'
  } else {
    drawdownText =
      Math.abs(drawdownDiff) < 0.005
        ? `最大回撤幅度均为 ${magnitudeA.toFixed(2)}%`
        : `最大回撤幅度${drawdownDiff > 0 ? '增加' : '减少'} ${Math.abs(drawdownDiff).toFixed(
            2,
          )} 个百分点`
  }

  return `在 ${a.startDate} ~ ${a.endDate} 的 ${a.tradingDays} 个共同交易日内，${[
    returnText,
    volText,
    drawdownText,
  ]
    .filter(Boolean)
    .join('，')}。${configText}上述差异仅为两种配置在该历史样本中的表现差异，不构成对未来收益的预测或买卖建议。`
})
</script>

<template>
  <div class="compare">
    <section class="setup">
      <div class="setup__head">
        <div>
          <h2 class="setup__title">对比研究条件</h2>
          <p class="setup__hint">两个方案使用同一区间、同一基准与同一再平衡口径。</p>
        </div>
        <span class="setup__badge">固定权重 · 日度再平衡 · 无交易成本</span>
      </div>

      <div class="setup__row">
        <label class="setup__field">
          <span>方案A</span>
          <el-select v-model="aId" size="small" placeholder="选择方案A" :disabled="!plans.length">
            <el-option v-for="plan in plans" :key="plan.id" :label="plan.name" :value="plan.id" />
          </el-select>
        </label>
        <label class="setup__field">
          <span>方案B</span>
          <el-select v-model="bId" size="small" placeholder="选择方案B" :disabled="!plans.length">
            <el-option v-for="plan in plans" :key="plan.id" :label="plan.name" :value="plan.id" />
          </el-select>
        </label>
        <label class="setup__field">
          <span>统一研究区间</span>
          <el-select v-model="range" size="small">
            <el-option v-for="item in PLAN_RANGES" :key="item.key" :label="item.label" :value="item.key" />
          </el-select>
        </label>
        <label class="setup__field">
          <span>统一比较基准</span>
          <el-select v-model="benchmark" size="small">
            <el-option v-for="name in BENCHMARK_OPTIONS" :key="name" :label="name" :value="name" />
          </el-select>
        </label>
        <el-button
          type="primary"
          class="setup__start"
          :disabled="!canCompare"
          :loading="comparing"
          @click="startCompare"
        >
          开始对比
        </el-button>
      </div>

      <p v-if="plans.length < 2" class="setup__empty">
        已保存方案少于两个，请先在组合工作台创建或复制方案。
        <button type="button" class="link-button" @click="emit('go-workspace')">
          返回组合工作台
        </button>
      </p>
      <p v-if="errorMessage" class="setup__error">{{ errorMessage }}</p>
    </section>

    <template v-if="resultA && resultB && planA && planB">
      <section class="overview">
        <article class="plan-overview">
          <header class="plan-overview__head">
            <div>
              <span class="plan-overview__tag plan-overview__tag--a">方案A</span>
              <h3 class="plan-overview__name">{{ planA.name }}</h3>
            </div>
            <span class="plan-overview__budget">预算 {{ planA.budget.toLocaleString('zh-CN') }}</span>
          </header>
          <div class="plan-overview__body">
            <svg viewBox="0 0 160 160" class="donut" role="img" aria-label="方案A资产配置环形图">
              <circle cx="80" cy="80" :r="DONUT_RADIUS" class="donut__track" />
              <circle
                v-for="segment in segmentsA"
                :key="segment.name"
                cx="80"
                cy="80"
                :r="DONUT_RADIUS"
                class="donut__segment"
                :stroke="segment.color"
                :stroke-dasharray="segment.dash"
                :stroke-dashoffset="segment.offset"
              />
              <text x="80" y="76" class="donut__value" text-anchor="middle">
                {{ planA.assets.length }}
              </text>
              <text x="80" y="96" class="donut__label" text-anchor="middle">项资产</text>
            </svg>
            <ul class="plan-legends">
              <li v-for="segment in segmentsA" :key="segment.name">
                <span class="plan-legends__dot" :style="{ background: segment.color }"></span>
                <span class="plan-legends__name">{{ segment.name }}</span>
                <span class="plan-legends__percent">{{ segment.percent.toFixed(1) }}%</span>
              </li>
            </ul>
          </div>
        </article>

        <article class="plan-overview">
          <header class="plan-overview__head">
            <div>
              <span class="plan-overview__tag plan-overview__tag--b">方案B</span>
              <h3 class="plan-overview__name">{{ planB.name }}</h3>
            </div>
            <span class="plan-overview__budget">预算 {{ planB.budget.toLocaleString('zh-CN') }}</span>
          </header>
          <div class="plan-overview__body">
            <svg viewBox="0 0 160 160" class="donut" role="img" aria-label="方案B资产配置环形图">
              <circle cx="80" cy="80" :r="DONUT_RADIUS" class="donut__track" />
              <circle
                v-for="segment in segmentsB"
                :key="segment.name"
                cx="80"
                cy="80"
                :r="DONUT_RADIUS"
                class="donut__segment"
                :stroke="segment.color"
                :stroke-dasharray="segment.dash"
                :stroke-dashoffset="segment.offset"
              />
              <text x="80" y="76" class="donut__value" text-anchor="middle">
                {{ planB.assets.length }}
              </text>
              <text x="80" y="96" class="donut__label" text-anchor="middle">项资产</text>
            </svg>
            <ul class="plan-legends">
              <li v-for="segment in segmentsB" :key="segment.name">
                <span class="plan-legends__dot" :style="{ background: segment.color }"></span>
                <span class="plan-legends__name">{{ segment.name }}</span>
                <span class="plan-legends__percent">{{ segment.percent.toFixed(1) }}%</span>
              </li>
            </ul>
          </div>
        </article>
      </section>

      <section class="curve">
        <div class="curve__head">
          <div>
            <h3 class="curve__title">累计收益对比</h3>
            <p class="curve__meta">
              {{ rangeOption.label }} · {{ resultA.startDate }} ~ {{ resultA.endDate }} ·
              {{ resultA.tradingDays }} 个共同交易日 · 基准 {{ benchmark }}
            </p>
            <p v-if="rangeFallbackNote" class="curve__note">{{ rangeFallbackNote }}</p>
          </div>
          <div class="curve__legend">
            <button
              v-for="item in chartSeries"
              :key="item.key"
              type="button"
              class="legend-toggle"
              :class="{ 'legend-toggle--off': !visible[item.key] }"
              @click="toggleSeries(item.key)"
            >
              <i
                class="legend-toggle__line"
                :class="{ 'legend-toggle__line--dashed': item.dashed }"
                :style="{ borderColor: item.color }"
              ></i>
              {{ item.label }}
            </button>
          </div>
        </div>

        <div v-if="priceChart" class="curve__chart">
          <svg
            :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
            class="curve-chart"
            role="img"
            aria-label="方案A、方案B与比较基准的累计收益对比曲线"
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
              class="curve-chart__grid"
            />
            <text
              v-for="(tick, index) in priceChart.yTicks"
              :key="`ty-${index}`"
              :x="PAD.left - 10"
              :y="tick.y + 4"
              class="curve-chart__tick"
              text-anchor="end"
            >
              {{ tick.text }}
            </text>
            <text
              v-for="(tick, index) in priceChart.xTicks"
              :key="`tx-${index}`"
              :x="tick.x"
              :y="CHART_H - 12"
              class="curve-chart__tick"
              :text-anchor="index === 0 ? 'start' : index === priceChart.xTicks.length - 1 ? 'end' : 'middle'"
            >
              {{ tick.text }}
            </text>

            <line
              :x1="PAD.left"
              :x2="CHART_W - PAD.right"
              :y1="priceChart.zeroY"
              :y2="priceChart.zeroY"
              class="curve-chart__zero"
            />

            <path
              v-for="line in priceChart.lines"
              :key="line.key"
              :d="line.path"
              class="curve-chart__line"
              :class="{ 'curve-chart__line--dashed': line.dashed }"
              :style="{ stroke: line.color }"
            />

            <line
              v-if="hoverPoint"
              :x1="hoverPoint.x"
              :x2="hoverPoint.x"
              :y1="PAD.top"
              :y2="CHART_H - PAD.bottom"
              class="curve-chart__crosshair"
            />
          </svg>

          <div
            v-if="hoverPoint"
            class="curve-chart__tooltip"
            :style="{ left: `${hoverPoint.left}%`, top: `${hoverPoint.top}%` }"
          >
            <span class="curve-chart__tooltip-date">{{ hoverPoint.date }}</span>
            <span class="curve-chart__tooltip-row is-a">
              方案A {{ formatPercent(hoverPoint.a === null ? null : hoverPoint.a - 1) }}
            </span>
            <span class="curve-chart__tooltip-row is-b">
              方案B {{ formatPercent(hoverPoint.b === null ? null : hoverPoint.b - 1) }}
            </span>
            <span
              v-if="hoverPoint.benchmark !== null"
              class="curve-chart__tooltip-row is-benchmark"
            >
              基准 {{ formatPercent(hoverPoint.benchmark - 1) }}
            </span>
          </div>
        </div>
        <div v-else class="curve__empty">请至少在图例中保留一条曲线</div>
      </section>

      <section class="metrics-panel">
        <div class="metrics-panel__head">
          <h3 class="metrics-panel__title">风险收益指标对比</h3>
          <span class="data-hint">变化值 = 方案B − 方案A，统一使用百分点</span>
        </div>
        <div class="metrics-table">
          <div class="metrics-table__head">
            <span>指标</span>
            <span>方案A</span>
            <span>方案B</span>
            <span>变化（B−A）</span>
          </div>
          <div v-for="row in metricRows" :key="row.key" class="metrics-table__row">
            <span class="metrics-table__label">
              {{ row.label }}
              <i class="metrics-table__hint">{{ row.hint }}</i>
            </span>
            <span class="metrics-table__value">{{ row.a }}</span>
            <span class="metrics-table__value">{{ row.b }}</span>
            <span class="metrics-table__diff">{{ row.diff }}</span>
          </div>
        </div>
        <p class="metrics-panel__note">
          回撤为负值，变化值转正表示回撤幅度减小；波动率与回撤需结合区间收益理解。
        </p>
      </section>

      <section class="diff-panel">
        <div class="diff-panel__head">
          <h3 class="diff-panel__title">资产配置差异</h3>
          <span class="data-hint">仅展示两个方案资产并集，缺失资产按 0% 计</span>
        </div>
        <ul class="diff-list">
          <li v-for="row in diffRows" :key="row.name" class="diff-row">
            <span class="diff-row__name">
              <i class="diff-row__dot" :style="{ background: row.color }"></i>
              {{ row.name }}
            </span>
            <div class="diff-row__bars">
              <div class="diff-bar">
                <span class="diff-bar__fill diff-bar__fill--a" :style="{ width: `${row.a}%` }"></span>
                <span class="diff-bar__text">{{ row.a.toFixed(1) }}%</span>
              </div>
              <div class="diff-bar">
                <span class="diff-bar__fill diff-bar__fill--b" :style="{ width: `${row.b}%` }"></span>
                <span class="diff-bar__text">{{ row.b.toFixed(1) }}%</span>
              </div>
            </div>
          </li>
        </ul>
        <div class="diff-legend">
          <span><i class="diff-legend__swatch diff-legend__swatch--a"></i>方案A 配置比例</span>
          <span><i class="diff-legend__swatch diff-legend__swatch--b"></i>方案B 配置比例</span>
        </div>
      </section>

      <section class="summary-card">
        <h3 class="summary-card__title">对比结果摘要</h3>
        <p class="summary-card__text">{{ summary }}</p>
      </section>

      <p class="compare__foot">
        价格为价格指数或本币价格口径，不含分红、未做汇率换算；两个方案统一采用固定权重、日度再平衡与无交易成本假设。
        全部结果为历史样本模拟，不构成投资建议。
      </p>
    </template>

    <section v-else class="compare__placeholder">
      <h2 class="compare__placeholder-title">尚未开始对比</h2>
      <p class="compare__placeholder-text">
        选择两个已保存方案并点击「开始对比」。结果使用真实历史价格序列在同一批共同交易日上重新计算，
        不预填任何模拟收益数值。
      </p>
    </section>
  </div>
</template>

<style scoped>
.compare {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.setup,
.overview,
.curve,
.metrics-panel,
.diff-panel,
.summary-card,
.compare__placeholder {
  padding: 22px 24px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.setup__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
}

.setup__title,
.curve__title,
.metrics-panel__title,
.diff-panel__title,
.summary-card__title {
  margin: 4px 0 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.curve__title,
.metrics-panel__title,
.diff-panel__title,
.summary-card__title {
  margin: 0;
}

.setup__hint {
  margin: 6px 0 0;
  max-width: 760px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.setup__badge {
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 13px;
  color: var(--text-muted);
  white-space: nowrap;
}

.setup__row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px 16px;
  margin-top: 16px;
}

.setup__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 160px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.setup__field :deep(.el-select) {
  width: 180px;
}

.setup__start {
  margin-left: auto;
}

.setup__empty,
.setup__error {
  margin: 12px 0 0;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  font-size: var(--fs-small);
}

.setup__empty {
  border: 1px dashed var(--border-strong);
  color: var(--text-secondary);
}

.setup__error {
  border-left: 2px solid var(--warn);
  background: var(--gold-soft);
  color: var(--text-primary);
}

.link-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: inherit;
  text-decoration: underline;
  cursor: pointer;
}

.overview {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  background: transparent;
  padding: 0;
  border: 0;
}

.plan-overview {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.plan-overview__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.plan-overview__tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 13px;
  font-weight: 700;
}

.plan-overview__tag--a {
  background: var(--purple-soft);
  color: var(--purple);
}

.plan-overview__tag--b {
  background: var(--orange-soft);
  color: var(--orange);
}

.plan-overview__name {
  margin: 6px 0 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.plan-overview__budget {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.plan-overview__body {
  display: grid;
  grid-template-columns: 160px minmax(0, 1fr);
  align-items: center;
  gap: 16px;
}

.donut {
  width: 160px;
  height: 160px;
  transform: rotate(-90deg);
}

.donut__track {
  fill: none;
  stroke: var(--bg-panel-2);
  stroke-width: 20;
}

.donut__segment {
  fill: none;
  stroke-width: 20;
}

.donut__value,
.donut__label {
  transform: rotate(90deg);
  transform-origin: 80px 80px;
  fill: var(--text-primary);
}

.donut__value {
  font-size: 24px;
  font-weight: 700;
}

.donut__label {
  font-size: 13px;
  fill: var(--text-muted);
}

.plan-legends {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.plan-legends li {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) 64px;
  align-items: center;
  gap: 8px;
  padding: 5px 0;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-aux);
}

.plan-legends li:last-child {
  border-bottom: 0;
}

.plan-legends__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.plan-legends__name {
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-legends__percent {
  text-align: right;
  font-weight: 600;
  color: var(--text-primary);
}

.curve__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.curve__meta {
  margin: 6px 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.curve__note {
  margin: 4px 0 0;
  font-size: var(--fs-aux);
  color: var(--warn);
}

.curve__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.legend-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.legend-toggle--off {
  opacity: 0.45;
  text-decoration: line-through;
}

.legend-toggle__line {
  display: inline-block;
  width: 18px;
  height: 0;
  border-top: 2px solid var(--purple);
}

.legend-toggle__line--dashed {
  border-top-style: dashed;
}

.curve__chart {
  position: relative;
}

.curve-chart {
  display: block;
  width: 100%;
  height: auto;
}

.curve-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.curve-chart__tick {
  fill: var(--chart-axis);
  font-size: 14px;
}

.curve-chart__zero {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.curve-chart__line {
  fill: none;
  stroke-width: 2.2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.curve-chart__line--dashed {
  stroke-width: 1.8;
  stroke-dasharray: 6 4;
}

.curve-chart__crosshair {
  stroke: var(--chart-zero);
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.curve-chart__tooltip {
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

.curve-chart__tooltip-date {
  color: var(--chart-tooltip-muted);
}

.curve-chart__tooltip-row {
  font-size: 13px;
}

.curve__empty {
  padding: 40px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.metrics-panel__head,
.diff-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.metrics-table__head,
.metrics-table__row {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) repeat(3, minmax(0, 1fr));
  gap: 12px;
  align-items: center;
  padding: 10px 0;
  font-size: var(--fs-small);
}

.metrics-table__head {
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-muted);
}

.metrics-table__row {
  border-bottom: 1px solid var(--border);
}

.metrics-table__row:last-child {
  border-bottom: 0;
}

.metrics-table__label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--text-primary);
  font-weight: 600;
}

.metrics-table__hint {
  font-size: 12px;
  font-weight: 400;
  font-style: normal;
  color: var(--text-muted);
}

.metrics-table__value {
  font-weight: 600;
  color: var(--text-primary);
}

.metrics-table__diff {
  font-weight: 600;
  color: var(--text-secondary);
}

.metrics-panel__note {
  margin: 12px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.diff-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.diff-row {
  display: grid;
  grid-template-columns: 180px minmax(0, 1fr);
  align-items: center;
  gap: 14px;
}

.diff-row__name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-small);
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.diff-row__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
}

.diff-row__bars {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.diff-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.diff-bar__fill {
  display: block;
  height: 12px;
  min-width: 0;
  border-radius: 3px;
  transition: width 0.2s ease;
}

.diff-bar__fill--a {
  background: var(--purple);
}

.diff-bar__fill--b {
  background: var(--orange);
}

.diff-bar__text {
  font-size: 13px;
  color: var(--text-muted);
  white-space: nowrap;
}

.diff-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-muted);
}

.diff-legend__swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  margin-right: 6px;
  border-radius: 2px;
}

.diff-legend__swatch--a {
  background: var(--purple);
}

.diff-legend__swatch--b {
  background: var(--orange);
}

.summary-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.summary-card__text {
  margin: 0;
  font-size: var(--fs-body);
  line-height: 1.75;
  color: var(--text-secondary);
}

.compare__placeholder-title {
  margin: 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.compare__placeholder-text {
  margin: 8px 0 0;
  max-width: 760px;
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--text-secondary);
}

.compare__foot {
  margin: 0;
  padding: 0 4px;
  font-size: var(--fs-aux);
  line-height: 1.7;
  color: var(--text-muted);
}

@media (max-width: 1180px) {
  .overview {
    grid-template-columns: minmax(0, 1fr);
  }

  .plan-overview__body {
    grid-template-columns: 140px minmax(0, 1fr);
  }

  .diff-row {
    grid-template-columns: 140px minmax(0, 1fr);
  }
}

@media (max-width: 760px) {
  .metrics-table__head {
    display: none;
  }

  .metrics-table__row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .metrics-table__label {
    grid-column: 1 / -1;
  }

  .diff-row {
    grid-template-columns: minmax(0, 1fr);
  }

  .setup__start {
    margin-left: 0;
  }
}
</style>
