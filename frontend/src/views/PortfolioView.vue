<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { getMarketSeries, listMarketAssets } from '@/api/market'
import InfoTip from '@/components/InfoTip.vue'
import PortfolioComparison from '@/components/PortfolioComparison.vue'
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
  portfolioCorrelation,
  slicePointsByDays,
  type AlignedPrices,
  type PortfolioResult,
} from '@/utils/portfolio'
import {
  DEFAULT_BUDGET,
  PLAN_RANGES,
  amountOf,
  analysisWeights,
  createPlan,
  loadPlans,
  planStateSignature,
  sanitizeAmount,
  sanitizeBudget,
  savePlans,
  splitEvenly,
  summarizeBudget,
  validateAllocation,
  weightOf,
  type PlanRange,
  type PortfolioPlan,
} from '@/utils/portfolioPlans'

type ViewTab = 'workspace' | 'comparison'
type ConfigMode = 'amount' | 'weight'

interface DraftAsset {
  name: string
  /** 模拟投入金额，工作台内的唯一数据源 */
  amount: number
}

const DEFAULT_ASSETS = ['沪深300', '标普500']
const BENCHMARK_OPTIONS = ['沪深300', '中证500', '创业板指', '恒生指数', '标普500', '纳斯达克100']
const DEFAULT_RANGE: PlanRange = '1y'
const DEFAULT_BENCHMARK = '沪深300'

const { isDark } = useTheme()

function makeDefaultDraft(): DraftAsset[] {
  const amounts = splitEvenly(DEFAULT_BUDGET, DEFAULT_ASSETS.length)
  return DEFAULT_ASSETS.map((name, index) => ({ name, amount: amounts[index] }))
}

const DEFAULT_SIGNATURE = planStateSignature({
  budget: DEFAULT_BUDGET,
  range: DEFAULT_RANGE,
  benchmark: DEFAULT_BENCHMARK,
  assets: makeDefaultDraft(),
})

const tab = ref<ViewTab>('workspace')
const mode = ref<ConfigMode>('amount')

const assets = ref<MarketAsset[]>([])
const seriesCache = ref<Record<string, Point[]>>({})
const loading = ref(true)
const loadError = ref('')

const budget = ref(DEFAULT_BUDGET)
const draft = ref<DraftAsset[]>(makeDefaultDraft())
const pendingName = ref('')
const range = ref<PlanRange>(DEFAULT_RANGE)
const benchmark = ref(DEFAULT_BENCHMARK)

const plans = ref<PortfolioPlan[]>([])
const activePlanId = ref<string | null>(null)
const storageNotice = ref('')

/** 生成时保留全量对齐数据与权重快照，区间切换在其上切片重算 */
const snapshot = ref<{
  aligned: AlignedPrices
  weights: { name: string; weight: number }[]
  benchmark: string
} | null>(null)
const resultSignature = ref<string | null>(null)
const generating = ref(false)
const generateError = ref('')

let controller: AbortController | null = null

/* ------------------------------ 基础派生 ------------------------------ */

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

const draftNames = computed(() => draft.value.map((item) => item.name))

const budgetSummary = computed(() => summarizeBudget(draft.value, budget.value))
const allocationCheck = computed(() => validateAllocation(draft.value, budget.value))
const totalValid = computed(() => allocationCheck.value.valid)

const currentSignature = computed(() =>
  planStateSignature({
    budget: budget.value,
    range: range.value,
    benchmark: benchmark.value,
    assets: draft.value,
  }),
)

/** 结果快照签名不含时间区间：区间切换会在快照上重新切片并重算 */
const analysisSignature = computed(() =>
  JSON.stringify({
    budget: budget.value,
    benchmark: benchmark.value,
    assets: draft.value.map((item) => [item.name, item.amount]),
  }),
)

const resultStale = computed(
  () => !!resultSignature.value && resultSignature.value !== analysisSignature.value,
)

const budgetStatusClass = computed(() => `budget-status--${budgetSummary.value.status}`)

const budgetStatusText = computed(() => {
  const summary = budgetSummary.value
  if (summary.status === 'exact') {
    return '预算已全部分配，可以生成分析'
  }
  if (summary.status === 'over') {
    return `超出预算 ${formatAmount(Math.abs(summary.remaining))}，禁止生成分析`
  }
  return `剩余预算 ${formatAmount(summary.remaining)}，需分配完成后才能生成分析`
})

const progressWidth = computed(() => `${Math.min(100, Math.max(0, budgetSummary.value.weightTotal))}%`)

function assetColor(index: number): string {
  return `var(--asset-${(index % 8) + 1})`
}

function formatAmount(value: number): string {
  if (!Number.isFinite(value)) {
    return '0'
  }
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: value % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })
}

function draftWeight(item: DraftAsset): number {
  return weightOf(item.amount, budget.value)
}

function assetCodeOf(name: string): string | null {
  return assets.value.find((asset) => asset.name === name)?.wind_code ?? null
}

/** 保存方案时同时保留资产名称与行情库资产代码 */
function draftPlanAssets(): { name: string; code: string | null; amount: number }[] {
  return draft.value.map((item) => ({
    name: item.name,
    code: assetCodeOf(item.name),
    amount: item.amount,
  }))
}

/* ------------------------------ 资产清单 ------------------------------ */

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
    await Promise.all([...DEFAULT_ASSETS, DEFAULT_BENCHMARK].map(ensureSeries))
    loading.value = false
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    loading.value = false
    loadError.value = error instanceof Error ? error.message : '资产清单加载失败'
  }
}

const stored = loadPlans()
plans.value = stored.plans
storageNotice.value = stored.notice

onMounted(load)

onBeforeUnmount(() => {
  controller?.abort()
})

/* ------------------------------ 金额 / 比例编辑 ------------------------------ */

function onAddAsset(name: string): void {
  if (!name) {
    return
  }
  if (draft.value.some((item) => item.name === name)) {
    pendingName.value = ''
    return
  }
  if (draft.value.length >= MAX_PORTFOLIO_ASSETS) {
    generateError.value = `最多选择 ${MAX_PORTFOLIO_ASSETS} 个资产`
    pendingName.value = ''
    return
  }
  // 新增资产默认 0 投入，不自动调整其他资产金额
  draft.value.push({ name, amount: 0 })
  pendingName.value = ''
  void ensureSeries(name)
}

function removeAsset(index: number): void {
  draft.value.splice(index, 1)
}

function setAmount(index: number, value: number | null | undefined): void {
  const item = draft.value[index]
  if (!item) {
    return
  }
  item.amount = sanitizeAmount(value)
}

function setWeight(index: number, value: number | null | undefined): void {
  const item = draft.value[index]
  if (!item) {
    return
  }
  const parsed = Number(value)
  const weight = Number.isFinite(parsed) ? Math.max(0, Math.min(100, parsed)) : 0
  item.amount = amountOf(weight, budget.value)
}

function setBudget(value: number | null | undefined): void {
  // 预算变化不修改任何资产金额，只重算比例、剩余与超额
  budget.value = sanitizeBudget(value)
}

function equalize(): void {
  const amounts = splitEvenly(budget.value, draft.value.length)
  draft.value.forEach((item, index) => {
    item.amount = amounts[index] ?? 0
  })
}

function clearAmounts(): void {
  draft.value.forEach((item) => {
    item.amount = 0
  })
}

/* ------------------------------ 方案管理 ------------------------------ */

const activePlan = computed(
  () => plans.value.find((plan) => plan.id === activePlanId.value) ?? null,
)

const dirty = computed(() => {
  const plan = activePlan.value
  if (!plan) {
    return false
  }
  return planStateSignature(plan) !== currentSignature.value
})

const hasUnsavedWork = computed(() =>
  activePlan.value ? dirty.value : currentSignature.value !== DEFAULT_SIGNATURE,
)

function persist(next: PortfolioPlan[]): boolean {
  plans.value = next
  const result = savePlans(next)
  if (!result.ok) {
    storageNotice.value = result.notice
    ElMessage.warning(result.notice)
  }
  return result.ok
}

function uniqueName(base: string): string {
  const names = new Set(plans.value.map((plan) => plan.name))
  if (!names.has(base)) {
    return base
  }
  let index = 2
  while (names.has(`${base} (${index})`)) {
    index += 1
  }
  return `${base} (${index})`
}

async function confirmDiscard(): Promise<boolean> {
  if (!hasUnsavedWork.value) {
    return true
  }
  try {
    await ElMessageBox.confirm(
      activePlan.value
        ? '当前方案存在未保存修改，切换后将丢失这些修改，是否继续？'
        : '当前配置尚未保存为方案，切换后将丢失这些配置，是否继续？',
      '存在未保存修改',
      {
        confirmButtonText: '继续',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
    return true
  } catch {
    return false
  }
}

function resetAnalysis(): void {
  snapshot.value = null
  resultSignature.value = null
  generateError.value = ''
}

async function loadPlan(plan: PortfolioPlan, skipConfirm = false): Promise<void> {
  if (!skipConfirm && !(await confirmDiscard())) {
    return
  }
  budget.value = plan.budget
  draft.value = plan.assets.map((asset) => ({ name: asset.name, amount: asset.amount }))
  range.value = plan.range
  benchmark.value = plan.benchmark
  activePlanId.value = plan.id
  resetAnalysis()
  await Promise.all(
    [...new Set([...plan.assets.map((asset) => asset.name), plan.benchmark])].map(ensureSeries),
  )
}

async function startNewPlan(): Promise<void> {
  if (!(await confirmDiscard())) {
    return
  }
  budget.value = DEFAULT_BUDGET
  draft.value = makeDefaultDraft()
  range.value = DEFAULT_RANGE
  benchmark.value = DEFAULT_BENCHMARK
  activePlanId.value = null
  resetAnalysis()
}

async function savePlan(): Promise<void> {
  if (!draft.value.length) {
    ElMessage.warning('请先添加资产')
    return
  }
  if (budget.value <= 0) {
    ElMessage.warning('模拟总预算需大于 0')
    return
  }
  const current = activePlan.value
  let name = ''
  try {
    const result = await ElMessageBox.prompt(
      '方案名称会显示在方案列表与对比页中',
      current ? '更新方案' : '保存方案',
      {
        confirmButtonText: '保存',
        cancelButtonText: '取消',
        inputValue: current?.name ?? uniqueName(`方案 ${plans.value.length + 1}`),
        inputValidator: (value: string) => (value && value.trim() ? true : '请输入方案名称'),
      },
    )
    name = result.value.trim()
  } catch {
    return
  }

  const assets = draftPlanAssets().map((asset) => ({
    ...asset,
    weight: weightOf(asset.amount, budget.value),
  }))

  if (current) {
    const next = plans.value.map((plan) =>
      plan.id === current.id
        ? {
            ...plan,
            name,
            budget: budget.value,
            assets,
            range: range.value,
            benchmark: benchmark.value,
            updatedAt: new Date().toISOString(),
          }
        : plan,
    )
    if (persist(next)) {
      ElMessage.success(`已更新方案「${name}」`)
    }
    return
  }

  const plan = createPlan({
    name,
    budget: budget.value,
    assets,
    range: range.value,
    benchmark: benchmark.value,
  })
  if (persist([...plans.value, plan])) {
    activePlanId.value = plan.id
    ElMessage.success(`已保存方案「${name}」`)
  }
}

async function copyStoredPlan(source: PortfolioPlan): Promise<void> {
  const plan = createPlan({
    name: uniqueName(`${source.name} 副本`),
    budget: source.budget,
    assets: source.assets,
    range: source.range,
    benchmark: source.benchmark,
  })
  if (!persist([...plans.value, plan])) {
    return
  }
  await loadPlan(plan, true)
  ElMessage.success(`已复制为「${plan.name}」`)
}

async function copyCurrent(): Promise<void> {
  if (!draft.value.length) {
    ElMessage.warning('请先添加资产')
    return
  }
  const baseName = activePlan.value ? `${activePlan.value.name} 副本` : `方案 ${plans.value.length + 1} 副本`
  const plan = createPlan({
    name: uniqueName(baseName),
    budget: budget.value,
    assets: draftPlanAssets(),
    range: range.value,
    benchmark: benchmark.value,
  })
  if (!persist([...plans.value, plan])) {
    return
  }
  await loadPlan(plan, true)
  ElMessage.success(`已复制为「${plan.name}」`)
}

async function renamePlan(plan: PortfolioPlan): Promise<void> {
  let name = ''
  try {
    const result = await ElMessageBox.prompt('方案名称', '重命名方案', {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: plan.name,
      inputValidator: (value: string) => (value && value.trim() ? true : '请输入方案名称'),
    })
    name = result.value.trim()
  } catch {
    return
  }
  const next = plans.value.map((item) =>
    item.id === plan.id ? { ...item, name, updatedAt: new Date().toISOString() } : item,
  )
  if (persist(next)) {
    ElMessage.success('方案已重命名')
  }
}

async function deletePlan(plan: PortfolioPlan): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除方案「${plan.name}」后无法恢复，确认删除？`,
      '删除方案',
      {
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  if (!persist(plans.value.filter((item) => item.id !== plan.id))) {
    return
  }
  if (activePlanId.value === plan.id) {
    activePlanId.value = null
  }
  ElMessage.success('方案已删除')
}

function planBarWeight(plan: PortfolioPlan, amount: number): number {
  return Math.min(100, weightOf(amount, plan.budget))
}

/* ------------------------------ 生成分析 ------------------------------ */

async function generate(): Promise<void> {
  const check = allocationCheck.value
  if (!check.valid) {
    generateError.value = check.message
    return
  }
  generating.value = true
  generateError.value = ''
  snapshot.value = null
  resultSignature.value = null

  try {
    const names = [...new Set([...draftNames.value, benchmark.value])]
    await Promise.all(names.map(ensureSeries))
    const missing = names.filter((name) => !seriesCache.value[name]?.length)
    if (missing.length) {
      throw new Error(`缺少历史行情：${missing.join('、')}`)
    }

    // 生成时对齐全量历史，图表区间切换时再按区间切片
    const aligned = alignPrices(
      names.map((name) => ({
        name,
        points: slicePointsByDays(seriesCache.value[name], null),
      })),
      MIN_COMMON_DATES,
    )
    if (!aligned) {
      throw new Error('所选资产共同交易日不足，暂无法进行组合模拟')
    }

    const weights = analysisWeights(draft.value, budget.value)
    if (!computePortfolio(aligned, weights, benchmark.value)) {
      throw new Error('组合计算失败，请检查权重与历史数据')
    }
    snapshot.value = { aligned, weights, benchmark: benchmark.value }
    resultSignature.value = analysisSignature.value
  } catch (error) {
    generateError.value = error instanceof Error ? error.message : '组合分析生成失败'
  } finally {
    generating.value = false
  }
}

/* ------------------------------ 图表区间 ------------------------------ */

const rangeOption = computed(
  () => PLAN_RANGES.find((item) => item.key === range.value) ?? PLAN_RANGES[1],
)

const rangeWindow = computed<{ aligned: AlignedPrices; insufficient: boolean } | null>(() => {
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
    // 历史不足以覆盖所选区间：回退到全部可用数据，并提示原因
    return { aligned: data.aligned, insufficient: true }
  }
  const prices: Record<string, number[]> = {}
  for (const [name, values] of Object.entries(data.aligned.prices)) {
    prices[name] = values.slice(start)
  }
  return { aligned: { dates: dates.slice(start), prices }, insufficient: false }
})

const windowedAligned = computed(() => rangeWindow.value?.aligned ?? null)

const result = computed<PortfolioResult | null>(() => {
  const data = windowedAligned.value
  const snap = snapshot.value
  if (!data || !snap) {
    return null
  }
  return computePortfolio(data, snap.weights, snap.benchmark)
})

const rangeFallbackNote = computed(() =>
  rangeWindow.value?.insufficient
    ? `所选区间共同交易日不足 ${MIN_COMMON_DATES} 天，已展示全部可用区间`
    : '',
)

/* ------------------------------ 配置环形图 ------------------------------ */

const DONUT_RADIUS = 70
const DONUT_CIRCUMFERENCE = 2 * Math.PI * DONUT_RADIUS

interface DonutSegment {
  name: string
  color: string
  dash: string
  offset: number
  percent: number
  amount: number
  remainder: boolean
}

const donutSegments = computed<DonutSegment[]>(() => {
  const summary = budgetSummary.value
  if (summary.status === 'over') {
    // 超额不做归一化，用整环警示 + 明确文案说明无效
    return [
      {
        name: '超额',
        color: 'var(--danger)',
        dash: `${DONUT_CIRCUMFERENCE} ${DONUT_CIRCUMFERENCE}`,
        offset: 0,
        percent: summary.weightTotal,
        amount: Math.abs(summary.remaining),
        remainder: false,
      },
    ]
  }
  let accumulated = 0
  const segments: DonutSegment[] = []
  draft.value.forEach((item, index) => {
    if (item.amount <= 0) {
      return
    }
    const fraction = summary.budget > 0 ? Math.min(1, item.amount / summary.budget) : 0
    segments.push({
      name: item.name,
      color: assetColor(index),
      dash: `${fraction * DONUT_CIRCUMFERENCE} ${DONUT_CIRCUMFERENCE}`,
      offset: -accumulated * DONUT_CIRCUMFERENCE,
      percent: weightOf(item.amount, summary.budget),
      amount: item.amount,
      remainder: false,
    })
    accumulated += fraction
  })
  if (accumulated < 0.9999) {
    const rest = Math.max(0, 1 - accumulated)
    segments.push({
      name: '未分配',
      color: 'var(--bg-hover)',
      dash: `${rest * DONUT_CIRCUMFERENCE} ${DONUT_CIRCUMFERENCE}`,
      offset: -accumulated * DONUT_CIRCUMFERENCE,
      percent: rest * 100,
      amount: summary.remaining,
      remainder: true,
    })
  }
  return segments
})

const donutCenterValue = computed(() =>
  budgetSummary.value.status === 'over' ? '超额' : `${budgetSummary.value.weightTotal.toFixed(1)}%`,
)

const donutCenterLabel = computed(() =>
  budgetSummary.value.status === 'over' ? '超出预算' : '已配置',
)

/* ------------------------------ 组合累计收益曲线 ------------------------------ */

const CHART_W = 1000
const CHART_H = 360
const PAD = { left: 64, right: 24, top: 24, bottom: 40 }
const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

const chartData = computed(() => {
  const data = result.value
  if (!data || data.dates.length < 2) {
    return null
  }
  const base = data.values[0]
  const portfolio = base > 0 ? data.values.map((value) => value / base) : data.values.slice()
  const benchmarkValues = data.benchmarkValues
  const benchmarkBase = benchmarkValues?.[0] ?? 0
  const benchmarkSeries =
    benchmarkValues && benchmarkBase > 0
      ? benchmarkValues.map((value) => value / benchmarkBase)
      : null
  return { dates: data.dates, portfolio, benchmark: benchmarkSeries }
})

const priceChart = computed(() => {
  const data = chartData.value
  if (!data || data.dates.length < 2) {
    return null
  }
  const allValues = [...data.portfolio, ...(data.benchmark ?? [])]
  const percentValues = allValues.map((value) => (value - 1) * 100)
  let lo = Math.min(...percentValues, 0)
  let hi = Math.max(...percentValues, 0)
  if (hi - lo < 1) {
    lo -= 1
    hi += 1
  }
  // 纵轴使用规则刻度（0.5/1/2/2.5/5/10…），并保证 0% 基准线一定落在刻度上
  const STEPS = [0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100]
  const step = STEPS.find((item) => (hi - lo) / item <= 5) ?? 100
  const tickMin = Math.floor(lo / step) * step
  const tickMax = Math.ceil(hi / step) * step
  const tickSpan = tickMax - tickMin || step

  const xFor = (index: number) => PAD.left + (index / (data.dates.length - 1)) * plotWidth
  const yForPercent = (percent: number) =>
    PAD.top + (1 - (percent - tickMin) / tickSpan) * plotHeight
  const yFor = (value: number) => yForPercent((value - 1) * 100)

  const buildPath = (values: number[]): string =>
    values
      .map(
        (value, index) =>
          `${index === 0 ? 'M' : 'L'}${xFor(index).toFixed(1)},${yFor(value).toFixed(1)}`,
      )
      .join(' ')

  const yTicks: { y: number; text: string }[] = []
  for (let percent = tickMin; percent <= tickMax + step * 0.001; percent += step) {
    const rounded = Math.round(percent * 100) / 100
    yTicks.push({
      y: yForPercent(rounded),
      text: `${Number.isInteger(rounded) ? rounded : rounded.toFixed(1)}%`,
    })
  }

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
  const prevPortfolio = index > 0 ? chart.portfolio[index - 1] : null
  const prevBenchmark = index > 0 && chart.benchmark ? chart.benchmark[index - 1] : null
  return {
    date: chart.dates[index],
    portfolio: chart.portfolio[index],
    benchmark: chart.benchmark ? chart.benchmark[index] : null,
    portfolioDaily:
      prevPortfolio && prevPortfolio !== 0 ? chart.portfolio[index] / prevPortfolio - 1 : null,
    benchmarkDaily:
      prevBenchmark !== null && chart.benchmark && prevBenchmark !== 0
        ? chart.benchmark[index] / prevBenchmark - 1
        : null,
    x: chart.xFor(index),
    y: chart.yFor(chart.portfolio[index]),
    left: (chart.xFor(index) / CHART_W) * 100,
    top: (chart.yFor(chart.portfolio[index]) / CHART_H) * 100,
  }
})

/* ------------------------------ 结果辅助分析 ------------------------------ */

const assetStats = computed(() => {
  const aligned = windowedAligned.value
  const data = result.value
  if (!aligned || !data) {
    return []
  }
  return assetPerformance(aligned, data.weights)
})

const correlationNames = computed(() => result.value?.weights.map((item) => item.name) ?? [])

const correlationMatrix = computed(() => {
  const aligned = windowedAligned.value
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

type ScatterPoint = {
  name: string
  x: number
  y: number
  color: string
  kind: 'asset' | 'benchmark' | 'portfolio'
}

type ScatterPlacedPoint = ScatterPoint & { cx: number; cy: number }

interface ScatterHoverItem {
  name: string
  x: number
  y: number
  color: string
}

const scatterHover = ref<{ items: ScatterHoverItem[]; left: number; top: number } | null>(null)

function onScatterEnter(point: ScatterPlacedPoint): void {
  const current = scatter.value
  if (!current) {
    return
  }
  const overlap = current.points.filter(
    (item) => Math.abs(item.cx - point.cx) < 0.5 && Math.abs(item.cy - point.cy) < 0.5,
  )
  scatterHover.value = {
    items: overlap.map((item) => ({ name: item.name, x: item.x, y: item.y, color: item.color })),
    left: (point.cx / current.W) * 100,
    top: (point.cy / current.H) * 100,
  }
}

function onScatterLeave(): void {
  scatterHover.value = null
}

const scatterLegend = computed(() => {
  const points = scatter.value?.points ?? []
  const order: Record<ScatterPoint['kind'], number> = { portfolio: 0, benchmark: 1, asset: 2 }
  return [...points].sort((a, b) => order[a.kind] - order[b.kind])
})

const scatter = computed(() => {
  const aligned = windowedAligned.value
  const data = result.value
  if (!aligned || !data) {
    return null
  }
  const stats = assetStats.value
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
        name: `${data.weights.length ? snapshot.value?.benchmark ?? benchmark.value : benchmark.value}（基准）`,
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

  const W = 640
  const H = 300
  const pad = { left: 56, right: 28, top: 28, bottom: 56 }
  const pw = W - pad.left - pad.right
  const ph = H - pad.top - pad.bottom
  const xFor = (value: number) => pad.left + ((value - xMin + xSpan * 0.08) / (xSpan * 1.16)) * pw
  const yFor = (value: number) => pad.top + (1 - (value - yMin + ySpan * 0.1) / (ySpan * 1.2)) * ph

  return {
    points: points.map((point) => {
      const cx = xFor(point.x)
      const cy = yFor(point.y)
      return { ...point, cx, cy }
    }),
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
        <h1 class="portfolio__title">投资组合</h1>
        <p class="portfolio__subtitle">
          基于真实历史价格序列的假设性配置研究，不构成投资建议。
        </p>
      </div>
    </header>

    <div class="portfolio__tabs" role="tablist" aria-label="投资组合二级栏目">
      <button
        type="button"
        role="tab"
        class="portfolio__tab"
        :class="{ 'portfolio__tab--active': tab === 'workspace' }"
        :aria-selected="tab === 'workspace'"
        @click="tab = 'workspace'"
      >
        <span class="portfolio__tab-index">01</span>
        <span class="portfolio__tab-label">组合工作台</span>
      </button>
      <button
        type="button"
        role="tab"
        class="portfolio__tab"
        :class="{ 'portfolio__tab--active': tab === 'comparison' }"
        :aria-selected="tab === 'comparison'"
        @click="tab = 'comparison'"
      >
        <span class="portfolio__tab-index">02</span>
        <span class="portfolio__tab-label">方案对比</span>
      </button>
    </div>

    <div v-if="loadError" class="portfolio__error">
      <p>{{ loadError }}</p>
      <button type="button" class="link-button" @click="load">重新加载</button>
    </div>

    <div v-if="loading" class="portfolio__loading">资产清单加载中</div>

    <template v-else>
      <div v-show="tab === 'workspace'" class="workspace">
        <section class="plans">
          <div class="plans__head">
            <div>
              <h2 class="plans__title">我的配置方案</h2>
              <p class="plans__hint">方案仅保存在当前浏览器，点击卡片载入。</p>
              <p v-if="storageNotice" class="plans__notice">{{ storageNotice }}</p>
            </div>
            <button type="button" class="plans__new" @click="startNewPlan">新建组合</button>
          </div>

          <div v-if="plans.length" class="plans__strip">
            <article
              v-for="plan in plans"
              :key="plan.id"
              class="plan-card"
              :class="{ 'plan-card--active': plan.id === activePlanId }"
              role="button"
              tabindex="0"
              @click="loadPlan(plan)"
              @keydown.enter="loadPlan(plan)"
            >
              <div class="plan-card__top">
                <span class="plan-card__name">{{ plan.name }}</span>
                <span class="plan-card__count">{{ plan.assets.length }} 项资产</span>
              </div>
              <div class="plan-card__meta">
                预算 {{ formatAmount(plan.budget) }}
                <span v-if="plan.id === activePlanId && dirty" class="plan-card__dirty">
                  存在未保存修改
                </span>
              </div>
              <div class="plan-card__bar" aria-hidden="true">
                <span
                  v-for="(asset, index) in plan.assets"
                  :key="asset.name"
                  class="plan-card__seg"
                  :style="{
                    width: `${planBarWeight(plan, asset.amount)}%`,
                    background: assetColor(index),
                  }"
                ></span>
              </div>
              <div class="plan-card__actions">
                <button type="button" @click.stop="copyStoredPlan(plan)">复制</button>
                <button type="button" @click.stop="renamePlan(plan)">重命名</button>
                <button type="button" class="plan-card__danger" @click.stop="deletePlan(plan)">
                  删除
                </button>
              </div>
            </article>
          </div>
          <p v-else class="plans__empty">
            暂无已保存方案。完成配置后点击「保存方案」，即可在方案对比中使用。
          </p>
        </section>

        <div class="portfolio__body">
          <section class="builder">
            <div class="builder__head">
              <div>
                <h2 class="builder__title">组合构建</h2>
                <p class="builder__hint">
                  {{ MIN_PORTFOLIO_ASSETS }}–{{ MAX_PORTFOLIO_ASSETS }} 个价格类资产，预算分配完成后生成分析。
                </p>
              </div>
            </div>

            <div class="budget">
              <label class="budget__label" for="portfolio-budget">模拟总预算</label>
              <el-input-number
                id="portfolio-budget"
                :model-value="budget"
                class="budget__input"
                :min="0"
                :step="1000"
                :precision="2"
                controls-position="right"
                @change="setBudget"
              />
              <span class="budget__hint">先设总预算，再分配给各资产；改预算不影响已填金额。</span>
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
                    :disabled="draftNames.includes(asset.name)"
                  />
                </el-option-group>
              </el-select>
              <span class="builder__add-hint">
                可选 {{ eligibleCount }} 项价格类资产 · 已选 {{ draft.length }}/{{ MAX_PORTFOLIO_ASSETS }}
              </span>
              <div class="mode-switch" role="group" aria-label="配置方式">
                <button
                  type="button"
                  class="mode-switch__button"
                  :class="{ 'mode-switch__button--active': mode === 'amount' }"
                  @click="mode = 'amount'"
                >
                  按金额配置
                </button>
                <button
                  type="button"
                  class="mode-switch__button"
                  :class="{ 'mode-switch__button--active': mode === 'weight' }"
                  @click="mode = 'weight'"
                >
                  按比例配置
                </button>
              </div>
            </div>

            <div class="holdings">
              <div class="holdings__head">
                <span>资产</span>
                <span>{{ mode === 'amount' ? '投入金额' : '配置比例' }}</span>
                <span>{{ mode === 'amount' ? '配置比例' : '投入金额' }}</span>
                <span>操作</span>
              </div>
              <div v-for="(item, index) in draft" :key="item.name" class="holdings__row">
                <span class="holdings__name">
                  <i class="holdings__dot" :style="{ background: assetColor(index) }"></i>
                  <span :title="item.name">{{ item.name }}</span>
                </span>

                <el-input-number
                  v-if="mode === 'amount'"
                  :model-value="item.amount"
                  class="holdings__input"
                  :min="0"
                  :step="1000"
                  :precision="2"
                  controls-position="right"
                  size="small"
                  @change="(value: number | undefined) => setAmount(index, value)"
                />
                <el-input-number
                  v-else
                  :model-value="draftWeight(item)"
                  class="holdings__input"
                  :min="0"
                  :max="100"
                  :step="1"
                  :precision="2"
                  controls-position="right"
                  size="small"
                  @change="(value: number | undefined) => setWeight(index, value)"
                />

                <span class="holdings__derived">
                  {{ mode === 'amount' ? `${draftWeight(item).toFixed(2)}%` : formatAmount(item.amount) }}
                </span>
                <button type="button" class="holdings__remove" @click="removeAsset(index)">
                  移除
                </button>
              </div>
              <p v-if="!draft.length" class="holdings__empty">
                尚未选择资产，请从上方下拉框添加。
              </p>
            </div>

            <div class="budget-status" :class="budgetStatusClass">
              <div class="budget-status__row">
                <span>已分配 <b>{{ formatAmount(budgetSummary.allocated) }}</b></span>
                <span>
                  {{ budgetSummary.status === 'over' ? '超额' : '剩余' }}
                  <b>{{ formatAmount(Math.abs(budgetSummary.remaining)) }}</b>
                </span>
                <span>已配置比例 <b>{{ budgetSummary.weightTotal.toFixed(2) }}%</b></span>
                <span class="budget-status__state">{{ budgetStatusText }}</span>
              </div>
              <div class="budget-status__track" aria-hidden="true">
                <span class="budget-status__fill" :style="{ width: progressWidth }"></span>
              </div>
            </div>

            <div class="builder__actions">
              <el-button size="small" :disabled="!draft.length" @click="equalize">等额分配</el-button>
              <el-button size="small" :disabled="!draft.length" @click="clearAmounts">清空配置</el-button>
              <el-button size="small" :disabled="!draft.length" @click="copyCurrent">复制当前方案</el-button>
              <el-button size="small" @click="savePlan">保存方案</el-button>
            </div>

            <div class="builder__settings">
              <label class="builder__field">
                <span>分析时间范围</span>
                <el-select v-model="range" size="small" class="builder__field-control">
                  <el-option
                    v-for="item in PLAN_RANGES"
                    :key="item.key"
                    :label="item.label"
                    :value="item.key"
                  />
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
              历史模拟，不代表真实交易账户收益。
              <InfoTip
                text="组合日收益 r(p,t) = Σ w(i) × r(i,t)，区间累计收益 = Π(1 + r) − 1；固定目标权重、日度再平衡，暂不计交易成本。"
              />
            </p>
          </section>

          <aside class="allocation">
            <div class="allocation__head">
              <h2 class="allocation__title">资产配置</h2>
              <span class="data-hint">随金额或比例实时联动</span>
            </div>

            <div class="allocation__chart">
              <svg viewBox="0 0 200 200" class="donut" role="img" aria-label="资产配置环形图">
                <circle cx="100" cy="100" :r="DONUT_RADIUS" class="donut__track" />
                <circle
                  v-for="segment in donutSegments"
                  :key="segment.name"
                  cx="100"
                  cy="100"
                  :r="DONUT_RADIUS"
                  class="donut__segment"
                  :stroke="segment.color"
                  :stroke-dasharray="segment.dash"
                  :stroke-dashoffset="segment.offset"
                />
                <text x="100" y="94" class="donut__value" text-anchor="middle">
                  {{ donutCenterValue }}
                </text>
                <text x="100" y="118" class="donut__label" text-anchor="middle">
                  {{ donutCenterLabel }}
                </text>
              </svg>
            </div>

            <ul class="allocation__legend">
              <li v-for="(item, index) in draft" :key="item.name" class="allocation__legend-row">
                <span class="allocation__dot" :style="{ background: assetColor(index) }"></span>
                <span class="allocation__name">{{ item.name }}</span>
                <span class="allocation__percent">{{ draftWeight(item).toFixed(1) }}%</span>
                <span class="allocation__amount">{{ formatAmount(item.amount) }}</span>
              </li>
              <li v-if="budgetSummary.remaining > 0" class="allocation__legend-row">
                <span class="allocation__dot allocation__dot--remainder"></span>
                <span class="allocation__name">未分配预算</span>
                <span class="allocation__percent">
                  {{ Math.max(0, 100 - budgetSummary.weightTotal).toFixed(1) }}%
                </span>
                <span class="allocation__amount">{{ formatAmount(budgetSummary.remaining) }}</span>
              </li>
              <li v-if="!draft.length" class="allocation__empty">暂无配置</li>
            </ul>

            <p v-if="budgetSummary.status === 'over'" class="allocation__over">
              预算超额 {{ formatAmount(Math.abs(budgetSummary.remaining)) }}，环形图不做归一化，
              当前配置不可用于生成分析。
            </p>
            <p v-else class="allocation__note">
              颜色仅用于区分资产，未分配预算显示为灰色。
            </p>
          </aside>
        </div>

        <section v-if="result && priceChart" class="results">
          <div class="results__head">
            <div>
              <h2 class="section-title">组合模拟结果</h2>
              <p class="results__meta">
                {{ rangeOption.label }} · {{ result.startDate }} ~ {{ result.endDate }} ·
                {{ result.tradingDays }} 个共同交易日 · 基准 {{ snapshot?.benchmark ?? benchmark }}
              </p>
              <p v-if="rangeFallbackNote" class="results__note">{{ rangeFallbackNote }}</p>
              <p v-if="resultStale" class="results__stale">
                当前配置或研究条件已变更，下方结果仍对应上一次生成的配置，请重新生成分析。
              </p>
            </div>
            <span class="results__tag">固定权重 · 日度再平衡 · 无交易成本</span>
          </div>

          <div class="metrics">
            <div class="metric">
              <span class="metric__label">
                累计收益率
                <InfoTip text="所选区间内按固定权重、日度再平衡累计；区间起点为 0%。" />
              </span>
              <span class="metric__value" :class="toneOf(result.cumulativeReturn)">
                {{ formatPercent(result.cumulativeReturn) }}
              </span>
              <span class="metric__hint">基准 {{ formatPercent(result.benchmarkReturn) }}</span>
            </div>
            <div class="metric">
              <span class="metric__label">
                年化波动率
                <InfoTip text="组合日收益标准差 × √252，按所选区间重新计算。" />
              </span>
              <span class="metric__value">{{ formatRatio(result.annualizedVolatility) }}</span>
            </div>
            <div class="metric">
              <span class="metric__label">
                最大回撤
                <InfoTip text="区间内净值相对历史最高值的最大跌幅。" />
              </span>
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
                  <i class="chart-panel__line chart-panel__line--benchmark"></i>基准
                  {{ snapshot?.benchmark ?? benchmark }}
                </span>
                <span class="chart-panel__zero-note">区间起点累计收益率为 0%</span>
              </div>
              <div class="chart-panel__ranges">
                <button
                  v-for="item in PLAN_RANGES"
                  :key="item.key"
                  type="button"
                  class="range-button"
                  :class="{ 'range-button--active': range === item.key }"
                  @click="range = item.key; clearHover()"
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
                <text
                  :x="CHART_W - PAD.right - 4"
                  :y="priceChart.zeroY - 6"
                  class="result-chart__zero-label"
                  text-anchor="end"
                >
                  0%
                </text>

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
                  组合 累计 {{ formatPercent(hoverPoint.portfolio - 1) }} · 当期
                  {{ formatPercent(hoverPoint.portfolioDaily) }}
                </span>
                <span v-if="hoverPoint.benchmark !== null" class="result-chart__tooltip-row">
                  基准 累计 {{ formatPercent(hoverPoint.benchmark - 1) }} · 当期
                  {{ formatPercent(hoverPoint.benchmarkDaily) }}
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
                  <span :class="toneOf(item.cumulativeReturn)">
                    {{ formatPercent(item.cumulativeReturn) }}
                  </span>
                  <span>{{ formatRatio(item.annualizedVolatility) }}</span>
                </div>
              </div>
              <p class="aux-panel__note">指数为价格指数，不含分红。</p>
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
              <p class="aux-panel__note">青绿 = 负相关，紫色 = 正相关。</p>
            </section>
          </div>

          <section class="scatter-panel">
            <div class="scatter-panel__head">
              <h3 class="aux-panel__title">风险收益比较</h3>
            </div>
            <div v-if="scatter" class="scatter-legend">
              <span
                v-for="item in scatterLegend"
                :key="`lg-${item.name}`"
                class="scatter-legend__item"
              >
                <i class="scatter-legend__dot" :style="{ background: item.color }"></i>
                <span class="scatter-legend__name">{{ item.name }}</span>
              </span>
            </div>
            <div v-if="scatter" class="scatter">
              <svg
                :viewBox="`0 0 ${scatter.W} ${scatter.H}`"
                class="scatter__svg"
                role="img"
                aria-label="组合与资产风险收益散点"
              >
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
                  :y="scatter.H - 36"
                  class="scatter__tick"
                  text-anchor="middle"
                >
                  {{ tick.text }}
                </text>
                <text
                  :x="(scatter.pad.left + scatter.W - scatter.pad.right) / 2"
                  :y="scatter.H - 8"
                  class="scatter__axis-label"
                  text-anchor="middle"
                >
                  年化波动率
                </text>
                <text
                  :x="14"
                  :y="scatter.H / 2"
                  class="scatter__axis-label"
                  text-anchor="middle"
                  :transform="`rotate(-90 14 ${scatter.H / 2})`"
                >
                  区间累计收益
                </text>
                <line
                  :x1="scatter.pad.left"
                  :x2="scatter.W - scatter.pad.right"
                  :y1="scatter.zeroY"
                  :y2="scatter.zeroY"
                  class="scatter__zero"
                />
                <g
                  v-for="point in scatter.points"
                  :key="`sp-${point.name}`"
                  @mouseenter="onScatterEnter(point)"
                  @mouseleave="onScatterLeave"
                >
                  <circle
                    :cx="point.cx"
                    :cy="point.cy"
                    :r="point.kind === 'portfolio' ? 6.5 : 4.5"
                    :fill="point.color"
                    class="scatter__dot"
                  />
                </g>
              </svg>

              <div
                v-if="scatterHover"
                class="scatter__tooltip"
                :style="{ left: `${scatterHover.left}%`, top: `${scatterHover.top}%` }"
              >
                <div
                  v-for="item in scatterHover.items"
                  :key="`tt-${item.name}`"
                  class="scatter__tooltip-row"
                >
                  <i class="scatter__tooltip-dot" :style="{ background: item.color }"></i>
                  <span class="scatter__tooltip-name">{{ item.name }}</span>
                  <span class="scatter__tooltip-meta">
                    波动 {{ (item.x * 100).toFixed(1) }}% · 收益 {{ (item.y * 100).toFixed(1) }}%
                  </span>
                </div>
              </div>
            </div>
          </section>
        </section>

        <section v-else class="placeholder">
          <h2 class="placeholder__title">尚未生成组合分析</h2>
          <p class="placeholder__text">
            设定模拟总预算并完成分配后点击「生成分析」，未生成前不展示任何数值。
          </p>
        </section>

        <section class="coverage">
          <div class="coverage__head">
            <div>
              <h2 class="coverage__title">资产可参与性核验</h2>
              <p class="coverage__note">
                当前行情库共 {{ assets.length }} 项资产（{{ priceCount }} 条价格序列、{{
                  yieldCount
                }}
                条收益率序列），其中 {{ eligibleCount }} 项价格类资产可参与模拟。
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
                    {{
                      assetEligibility(asset).eligible
                        ? assetEligibility(asset).caveat
                        : assetEligibility(asset).reason
                    }}
                  </span>
                </li>
              </ul>
            </div>
          </div>

          <p class="coverage__foot">
            指数为价格指数，不含分红；商品期货连续合约口径尚未核验；跨币种按本币价格计算，未做汇率换算。
          </p>
        </section>
      </div>

      <div v-show="tab === 'comparison'">
        <PortfolioComparison :plans="plans" @go-workspace="tab = 'workspace'" />
      </div>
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

.portfolio__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--border);
}

.portfolio__tab {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  padding: 10px 16px;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  cursor: pointer;
}

.portfolio__tab:hover {
  background: var(--bg-panel-2);
  color: var(--text-primary);
}

.portfolio__tab--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
}

.portfolio__tab-index {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.08em;
  opacity: 0.72;
}

.portfolio__tab-label {
  font-size: var(--fs-small);
  font-weight: 600;
}

.portfolio__tab-en {
  font-size: 12px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  opacity: 0.72;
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

.workspace {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

/* ---------- 我的配置方案 ---------- */

.plans {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.plans__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.plans__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.plans__hint {
  margin: 6px 0 0;
  max-width: 780px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.plans__notice {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--warn);
}

.plans__new {
  padding: 7px 14px;
  border: 1px solid var(--select-border);
  border-radius: var(--radius-control);
  background: var(--select-bg);
  color: var(--select-text);
  font-family: inherit;
  font-size: var(--fs-aux);
  font-weight: 600;
  cursor: pointer;
}

.plans__strip {
  display: flex;
  gap: 12px;
  margin-top: 14px;
  padding-bottom: 6px;
  overflow-x: auto;
}

.plan-card {
  flex: 0 0 240px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.plan-card:hover {
  border-color: var(--border-strong);
}

.plan-card--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
}

.plan-card--active .plan-card__name,
.plan-card--active .plan-card__meta,
.plan-card--active .plan-card__count {
  color: var(--select-text);
}

.plan-card__top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.plan-card__name {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-card__count {
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
}

.plan-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-muted);
}

.plan-card__dirty {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--gold-soft);
  color: var(--warn);
  font-size: 12px;
}

.plan-card__bar {
  display: flex;
  height: 8px;
  border-radius: 4px;
  overflow: hidden;
  background: var(--bg-hover);
}

.plan-card__seg {
  display: block;
  height: 100%;
}

.plan-card__actions {
  display: flex;
  gap: 10px;
  font-size: 13px;
}

.plan-card__actions button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-muted);
  font-family: inherit;
  font-size: 13px;
  cursor: pointer;
}

.plan-card__actions button:hover {
  color: var(--text-primary);
}

.plan-card__danger:hover {
  color: var(--danger) !important;
}

.plans__empty {
  margin: 14px 0 0;
  padding: 14px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

/* ---------- 组合构建 ---------- */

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

.budget {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  margin-top: 16px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.budget__label {
  font-size: var(--fs-aux);
  font-weight: 600;
  color: var(--text-secondary);
}

.budget__input {
  width: 180px;
}

.budget__hint {
  flex: 1;
  min-width: 220px;
  font-size: 13px;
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
  font-size: 13px;
  color: var(--text-muted);
}

.mode-switch {
  display: inline-flex;
  margin-left: auto;
}

.mode-switch__button {
  padding: 5px 14px;
  border: 1px solid var(--border);
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 13px;
  cursor: pointer;
}

.mode-switch__button + .mode-switch__button {
  margin-left: -1px;
}

.mode-switch__button:first-child {
  border-radius: var(--radius-control) 0 0 var(--radius-control);
}

.mode-switch__button:last-child {
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.mode-switch__button--active {
  position: relative;
  z-index: 1;
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.holdings {
  display: flex;
  flex-direction: column;
}

.holdings__head,
.holdings__row {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) 150px 120px 56px;
  align-items: center;
  gap: 12px;
  padding: 8px 4px;
}

.holdings__head {
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-muted);
}

.holdings__row {
  border-bottom: 1px solid var(--border);
}

.holdings__row:last-of-type {
  border-bottom: 0;
}

.holdings__name {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: var(--fs-small);
  color: var(--text-primary);
}

.holdings__name span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.holdings__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
}

.holdings__input {
  width: 150px;
}

.holdings__derived {
  font-size: var(--fs-small);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.holdings__remove {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-muted);
  font-family: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.holdings__remove:hover {
  color: var(--up);
}

.holdings__empty {
  margin: 0;
  padding: 14px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.budget-status {
  margin-top: 12px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  font-size: var(--fs-small);
  color: var(--text-secondary);
}

.budget-status__row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 18px;
}

.budget-status__row b {
  font-size: var(--fs-small);
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.budget-status__state {
  margin-left: auto;
  font-size: 13px;
}

.budget-status__track {
  height: 6px;
  margin-top: 10px;
  border-radius: 3px;
  background: var(--bg-hover);
  overflow: hidden;
}

.budget-status__fill {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--select-teal-border);
  transition: width 0.2s ease, background-color 0.2s ease;
}

.budget-status--exact {
  border-color: var(--select-teal-border);
  background: var(--select-teal-bg);
}

.budget-status--exact .budget-status__state {
  color: var(--select-teal-text);
  font-weight: 600;
}

.budget-status--under,
.budget-status--empty {
  border-color: var(--border-strong);
}

.budget-status--under .budget-status__state,
.budget-status--empty .budget-status__state {
  color: var(--text-muted);
}

.budget-status--over {
  border-color: var(--danger);
  background: var(--up-soft);
}

.budget-status--over b,
.budget-status--over .budget-status__state {
  color: var(--danger);
  font-weight: 600;
}

.budget-status--over .budget-status__fill {
  background: var(--danger);
}

.builder__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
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

/* ---------- 右侧配置 ---------- */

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
  font-size: 26px;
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
  grid-template-columns: 10px minmax(0, 1fr) 64px 88px;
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

.allocation__dot--remainder {
  background: var(--bg-hover);
  border: 1px solid var(--border-strong);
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
  text-align: right;
}

.allocation__amount {
  text-align: right;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.allocation__empty {
  padding: 10px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.allocation__note,
.allocation__over {
  margin: 12px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.allocation__over {
  color: var(--danger);
}

/* ---------- 结果区 ---------- */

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

.results__note {
  margin: 4px 0 0;
  font-size: var(--fs-aux);
  color: var(--warn);
}

.results__stale {
  margin: 6px 0 0;
  padding: 6px 10px;
  border-left: 2px solid var(--orange);
  background: var(--orange-soft);
  font-size: var(--fs-aux);
  color: var(--text-primary);
}

.results__tag {
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 13px;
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
  font-size: 13px;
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

.chart-panel__zero-note {
  padding-left: 12px;
  border-left: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-muted);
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

.result-chart__zero-label {
  fill: var(--chart-axis);
  font-size: 13px;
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
  font-size: 13px;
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
  font-size: 13px;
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
  font-size: 13px;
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
  font-size: 13px;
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
  font-size: 13px;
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
  font-size: 13px;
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
  position: relative;
}

.scatter-legend {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px 16px;
  margin: 0 0 14px;
}

.scatter-legend__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-secondary);
}

.scatter-legend__dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex: 0 0 auto;
}

.scatter-legend__name {
  white-space: nowrap;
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
  font-size: 13px;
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

.scatter__axis-label {
  fill: var(--chart-axis);
  font-size: 13px;
}

.scatter__tooltip {
  position: absolute;
  transform: translate(-50%, calc(-100% - 12px));
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 12px;
  border-radius: var(--radius-control);
  background: var(--chart-tooltip-bg);
  color: var(--chart-tooltip-text);
  font-size: var(--fs-aux);
  white-space: nowrap;
  pointer-events: none;
  box-shadow: var(--shadow-raised);
  z-index: 2;
}

.scatter__tooltip-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.scatter__tooltip-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 auto;
}

.scatter__tooltip-name {
  font-weight: 600;
  color: var(--chart-tooltip-text);
}

.scatter__tooltip-meta {
  color: var(--chart-tooltip-muted);
  font-size: 12px;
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
  font-size: 12px;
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
  font-size: 12px;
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

  .holdings__head {
    display: none;
  }

  .holdings__row {
    grid-template-columns: minmax(0, 1fr) 150px;
  }

  .holdings__derived,
  .holdings__remove {
    grid-column: 2;
    text-align: right;
  }

  .mode-switch {
    margin-left: 0;
  }

  .builder__generate {
    margin-left: 0;
  }

  .portfolio__tab-en {
    display: none;
  }
}
</style>
