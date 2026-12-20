<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  getMarketCompare,
  getMarketRanking,
  getMarketSeries,
  listMarketAssets,
} from '@/api/market'
import InfoTip from '@/components/InfoTip.vue'
import MarketCompareChart from '@/components/MarketCompareChart.vue'
import MarketLineChart from '@/components/MarketLineChart.vue'
import MarketRankingChart from '@/components/MarketRankingChart.vue'
import StateQuadrantPanel from '@/components/StateQuadrantPanel.vue'
import { useMarketAlertLink } from '@/composables/useMarketAlertLink'
import type {
  MarketAsset,
  MarketCompareResponse,
  MarketRankingResponse,
  MarketSeries,
} from '@/types/market'
import { isAbortError } from '@/utils/format'
import {
  captureSvgImage,
  exportMarketReportDocx,
  exportMarketReportPdf,
  type MarketReportPayload,
  type ReportMetric,
} from '@/utils/marketReport'
import { MARKET_CATEGORY_ORDER } from '@/utils/marketOverview'

type RangeKey = '1m' | '3m' | '1y' | '3y' | 'all'
type ViewMode = 'single' | 'compare' | 'ranking'

const props = withDefaults(
  defineProps<{
    /** 从市场总览或其他页面跳转时带入的资产名称 */
    initialAsset?: string | null
  }>(),
  { initialAsset: null },
)

defineEmits<{
  (event: 'open-research', key: string): void
}>()

const RANGE_OPTIONS: { label: string; value: RangeKey; days: number | null }[] = [
  { label: '近1月', value: '1m', days: 31 },
  { label: '近3月', value: '3m', days: 92 },
  { label: '近1年', value: '1y', days: 366 },
  { label: '近3年', value: '3y', days: 1096 },
  { label: '全部', value: 'all', days: null },
]

const assets = ref<MarketAsset[]>([])
const keyword = ref('')
const selectedName = ref('')
const series = ref<MarketSeries | null>(null)
const range = ref<RangeKey>('1y')
const loading = ref(false)
const assetLoading = ref(false)
const errorMessage = ref('')

const MAX_COMPARE = 5
const viewMode = ref<ViewMode>('single')
const compareNames = ref<string[]>([])
const compareData = ref<MarketCompareResponse | null>(null)
const compareLoading = ref(false)
const compareError = ref('')
const rankingData = ref<MarketRankingResponse | null>(null)
const rankingLoading = ref(false)
const rankingError = ref('')

let compareController: AbortController | null = null
let rankingController: AbortController | null = null

let seriesController: AbortController | null = null

// 异动悬浮窗与走势图的共享选中状态（模块级单例）。
const { selectedAlert, setLocate, clearAlert } = useMarketAlertLink()

/** 由异动联动触发的临时定位日期：命中后将可视窗口收敛到该日前后约 40 个交易日。 */
const locateDate = ref('')
/** 快速连续点击异动时的竞态令牌：仅最新一次选中的结果会被应用。 */
let locateSeq = 0
const assetsScroll = ref<HTMLElement | null>(null)

/** 资产分类与顺序与「市场总览」左侧导航保持一致，组内保持接口返回顺序。 */
const filteredGroups = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  const groups: { category: string; items: MarketAsset[] }[] = []

  for (const category of MARKET_CATEGORY_ORDER) {
    const items = assets.value.filter((asset) => {
      if (asset.category !== category) {
        return false
      }
      if (!text) {
        return true
      }
      return (
        asset.name.toLowerCase().includes(text) ||
        (asset.wind_code ?? '').toLowerCase().includes(text)
      )
    })
    if (items.length) {
      groups.push({ category, items })
    }
  }
  return groups
})

const selectedAsset = computed(
  () => assets.value.find((asset) => asset.name === selectedName.value) ?? null,
)

const visiblePoints = computed<[string, number][]>(() => {
  const all = series.value?.points ?? []
  if (!all.length) {
    return all
  }
  // 异动联动定位：优先展示触发日前约 30 个交易日、后最多 10 个已有交易日。
  if (locateDate.value) {
    const index = all.findIndex((point) => point[0] === locateDate.value)
    if (index >= 0) {
      const start = Math.max(0, index - 30)
      const end = Math.min(all.length - 1, index + 10)
      return all.slice(start, end + 1)
    }
  }
  const option = RANGE_OPTIONS.find((item) => item.value === range.value)
  if (!option?.days) {
    return all
  }
  const lastDate = Date.parse(all[all.length - 1][0])
  const cutoff = lastDate - option.days * 24 * 60 * 60 * 1000
  const startIndex = all.findIndex((point) => Date.parse(point[0]) >= cutoff)
  return startIndex <= 0 ? all : all.slice(startIndex)
})

/**
 * 当前选中异动在可视行情中的落点。
 * 仅当选中异动属于当前资产且其触发日期仍在可视区间内时才返回标记，
 * 否则返回 null（图表不绘制任何点，避免在错误位置或旧资产上标记）。
 */
const alertMarkerPoint = computed(() => {
  const alert = selectedAlert.value
  if (!alert || alert.assetName !== selectedName.value) {
    return null
  }
  const index = visiblePoints.value.findIndex((point) => point[0] === alert.triggerDate)
  if (index < 0) {
    return null
  }
  const point = visiblePoints.value[index]
  return { date: point[0], value: point[1] }
})

const latestPoint = computed(() =>
  visiblePoints.value.length ? visiblePoints.value[visiblePoints.value.length - 1] : null,
)

const stats = computed(() => {
  const points = visiblePoints.value
  if (points.length < 2) {
    return null
  }
  const first = points[0][1]
  const last = points[points.length - 1][1]
  const values = points.map((point) => point[1])
  const isYield = series.value?.field === 'yield'
  const delta = last - first
  return {
    firstDate: points[0][0],
    lastDate: points[points.length - 1][0],
    latest: last,
    max: Math.max(...values),
    min: Math.min(...values),
    changeText: isYield
      ? `${delta >= 0 ? '+' : ''}${(delta * 100).toFixed(1)}bp`
      : `${delta >= 0 ? '+' : ''}${((delta / (first || 1)) * 100).toFixed(2)}%`,
    rising: delta >= 0,
    count: points.length,
    isYield,
  }
})

const TRADING_DAYS = 252
const RISK_FREE_RATE = 0.02

function dailyReturns(values: number[]): number[] {
  const returns: number[] = []
  for (let index = 1; index < values.length; index += 1) {
    const previous = values[index - 1]
    if (previous !== 0) {
      returns.push(values[index] / previous - 1)
    }
  }
  return returns
}

function annualizedReturn(values: number[]): number | null {
  if (values.length < 20 || values[0] <= 0) {
    return null
  }
  const growth = values[values.length - 1] / values[0]
  return growth ** (TRADING_DAYS / (values.length - 1)) - 1
}

function annualizedVolatility(values: number[]): number | null {
  const returns = dailyReturns(values)
  if (returns.length < 20) {
    return null
  }
  const mean = returns.reduce((sum, item) => sum + item, 0) / returns.length
  const variance =
    returns.reduce((sum, item) => sum + (item - mean) ** 2, 0) / (returns.length - 1)
  return Math.sqrt(variance) * Math.sqrt(TRADING_DAYS)
}

function annualizedVolatilityBp(values: number[]): number | null {
  if (values.length < 21) {
    return null
  }
  const changes: number[] = []
  for (let index = 1; index < values.length; index += 1) {
    changes.push((values[index] - values[index - 1]) * 100)
  }
  const mean = changes.reduce((sum, item) => sum + item, 0) / changes.length
  const variance =
    changes.reduce((sum, item) => sum + (item - mean) ** 2, 0) / (changes.length - 1)
  return Math.sqrt(variance) * Math.sqrt(TRADING_DAYS)
}

function maxDrawdown(
  points: [string, number][],
): { value: number; peakDate: string; troughDate: string } | null {
  if (points.length < 2) {
    return null
  }
  let peak = points[0][1]
  let peakIndex = 0
  let worst = 0
  let worstPeakIndex = 0
  let worstTroughIndex = 0
  for (let index = 1; index < points.length; index += 1) {
    const value = points[index][1]
    if (value > peak) {
      peak = value
      peakIndex = index
    }
    const drawdown = peak === 0 ? 0 : value / peak - 1
    if (drawdown < worst) {
      worst = drawdown
      worstPeakIndex = peakIndex
      worstTroughIndex = index
    }
  }
  return {
    value: worst,
    peakDate: points[worstPeakIndex][0],
    troughDate: points[worstTroughIndex][0],
  }
}

function movingAverageSeries(values: number[], period: number): number[] {
  const factor = 2 / (period + 1)
  const result = [values[0]]
  for (let index = 1; index < values.length; index += 1) {
    result.push(values[index] * factor + result[index - 1] * (1 - factor))
  }
  return result
}

function computeRsi(values: number[], period = 14): number | null {
  if (values.length <= period) {
    return null
  }
  let gain = 0
  let loss = 0
  for (let index = 1; index <= period; index += 1) {
    const delta = values[index] - values[index - 1]
    if (delta >= 0) {
      gain += delta
    } else {
      loss -= delta
    }
  }
  let averageGain = gain / period
  let averageLoss = loss / period
  for (let index = period + 1; index < values.length; index += 1) {
    const delta = values[index] - values[index - 1]
    averageGain = (averageGain * (period - 1) + Math.max(delta, 0)) / period
    averageLoss = (averageLoss * (period - 1) + Math.max(-delta, 0)) / period
  }
  if (averageLoss === 0) {
    return 100
  }
  return 100 - 100 / (1 + averageGain / averageLoss)
}

function computeMacd(
  values: number[],
): { dif: number; dea: number; histogram: number } | null {
  if (values.length < 35) {
    return null
  }
  const fast = movingAverageSeries(values, 12)
  const slow = movingAverageSeries(values, 26)
  const dif = values.map((_, index) => fast[index] - slow[index])
  const dea = movingAverageSeries(dif, 9)
  const lastIndex = values.length - 1
  return {
    dif: dif[lastIndex],
    dea: dea[lastIndex],
    histogram: (dif[lastIndex] - dea[lastIndex]) * 2,
  }
}

interface MetricCard {
  label: string
  value: string
  hint: string
  tip?: string
  tone?: 'up' | 'down'
}

const extraCards = computed<MetricCard[]>(() => {
  const points = visiblePoints.value
  if (points.length < 2) {
    return []
  }
  const values = points.map((point) => point[1])
  const isYield = series.value?.field === 'yield'
  const cards: MetricCard[] = []
  const rsi = computeRsi(values)
  const macd = computeMacd(values)

  if (isYield) {
    const volatilityBp = annualizedVolatilityBp(values)
    cards.push({
      label: '年化波动',
      value: volatilityBp === null ? '—' : `${volatilityBp.toFixed(1)}bp`,
      hint: '',
      tip: '日变动标准差 × √252。',
    })
  } else {
    const annualReturn = annualizedReturn(values)
    const volatility = annualizedVolatility(values)
    const drawdown = maxDrawdown(points)
    const sharpe =
      annualReturn !== null && volatility !== null && volatility > 0
        ? (annualReturn - RISK_FREE_RATE) / volatility
        : null
    cards.push({
      label: '年化收益率',
      value:
        annualReturn === null
          ? '—'
          : `${annualReturn >= 0 ? '+' : ''}${(annualReturn * 100).toFixed(2)}%`,
      hint: '',
      tip: '按 252 个交易日年化：把区间累计收益换算为年化收益率。',
      tone: annualReturn === null ? undefined : annualReturn >= 0 ? 'up' : 'down',
    })
    cards.push({
      label: '年化波动率',
      value: volatility === null ? '—' : `${(volatility * 100).toFixed(2)}%`,
      hint: '',
      tip: '日收益标准差 × √252。',
    })
    cards.push({
      label: '最大回撤',
      value: drawdown === null ? '—' : `${(drawdown.value * 100).toFixed(2)}%`,
      hint: drawdown === null ? '区间过短' : `${drawdown.peakDate} → ${drawdown.troughDate}`,
    })
    cards.push({
      label: '夏普比率',
      value: sharpe === null ? '—' : sharpe.toFixed(2),
      hint: `无风险利率按 ${(RISK_FREE_RATE * 100).toFixed(1)}%`,
    })
  }

  cards.push({
    label: 'RSI(14)',
    value: rsi === null ? '—' : rsi.toFixed(1),
    hint: rsi === null ? '数据不足 15 个交易日' : rsi >= 70 ? '超买区间' : rsi <= 30 ? '超卖区间' : '中性区间',
  })
  cards.push({
    label: 'MACD(12,26,9)',
    value: macd === null ? '—' : `${macd.histogram >= 0 ? '+' : ''}${macd.histogram.toFixed(3)}`,
    hint: macd === null ? '数据不足 35 个交易日' : `DIF ${macd.dif.toFixed(3)} / DEA ${macd.dea.toFixed(3)}`,
    tone: macd === null ? undefined : macd.histogram >= 0 ? 'up' : 'down',
  })
  return cards
})

function formatValue(value: number, isYield: boolean): string {
  if (isYield) {
    return `${value.toFixed(3)}%`
  }
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

/** 生成可直接粘贴到聊天工具的分享文本：资产、点数、涨跌与计算指标。 */
function buildQuoteText(): string {
  const asset = selectedAsset.value
  const current = stats.value
  if (!asset || !current) {
    return ''
  }
  const isYield = current.isYield
  const lines = [
    `${asset.name}${asset.wind_code ? `（${asset.wind_code}）` : ''}`,
    `最新${isYield ? '收益率' : '收盘价'}：${formatValue(current.latest, isYield)}（${current.lastDate}）`,
    `区间涨跌：${current.changeText}（${rangeLabel.value}，${current.firstDate} 起）`,
    `区间最高 / 最低：${formatValue(current.max, isYield)} / ${formatValue(current.min, isYield)}（${current.count} 个样本）`,
    `数据区间：${asset.start_date ?? '--'} 至 ${asset.end_date ?? '--'}，共 ${asset.row_count ?? '--'} 条`,
  ]
  for (const card of extraCards.value) {
    lines.push(`${card.label}：${card.value}${card.hint ? `（${card.hint}）` : ''}`)
  }
  return lines.join('\n')
}

async function copyQuote(): Promise<void> {
  const text = buildQuoteText()
  if (!text) {
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('行情已复制')
  } catch {
    ElMessage.error('复制失败，请检查浏览器的剪贴板权限')
  }
}

const chartWrap = ref<HTMLElement | null>(null)
const quadrantWrap = ref<HTMLElement | null>(null)
const exporting = ref(false)

/** 图表栅格化背景取容器底色，深色主题下导出的图表保持原观感。 */
function containerBackground(element: HTMLElement | null): string {
  if (!element) {
    return '#ffffff'
  }
  const color = window.getComputedStyle(element).backgroundColor
  return color && color !== 'rgba(0, 0, 0, 0)' ? color : '#ffffff'
}

async function buildReportPayload(): Promise<MarketReportPayload | null> {
  const asset = selectedAsset.value
  const current = stats.value
  if (!asset || !current) {
    return null
  }
  const isYield = current.isYield
  const fieldLabel = isYield ? '收益率' : '收盘价'
  const metrics: ReportMetric[] = [
    {
      label: isYield ? '最新收益率' : '最新值',
      value: formatValue(current.latest, isYield),
      hint: current.lastDate,
    },
    { label: '区间涨跌', value: current.changeText, hint: `${current.firstDate} 起` },
    { label: '区间最高', value: formatValue(current.max, isYield), hint: `${current.count} 个样本` },
    {
      label: '区间最低',
      value: formatValue(current.min, isYield),
      hint: `${asset.start_date ?? '--'} 至 ${asset.end_date ?? '--'}`,
    },
    { label: 'Wind 代码', value: asset.wind_code ?? '--', hint: `${asset.category} · ${fieldLabel}` },
    {
      label: '历史数据条数',
      value: `${asset.row_count ?? '--'}`,
      hint: `当前区间 ${current.count} 个交易日`,
    },
    ...extraCards.value.map((card) => ({ label: card.label, value: card.value, hint: card.hint })),
  ]
  const [chart, quadrant] = await Promise.all([
    captureSvgImage(chartWrap.value?.querySelector('svg'), containerBackground(chartWrap.value)),
    captureSvgImage(
      quadrantWrap.value?.querySelector('svg'),
      containerBackground(quadrantWrap.value),
    ),
  ])
  return {
    title: `${asset.name}${asset.wind_code ? `（${asset.wind_code}）` : ''}`,
    subtitle: `${asset.category} · ${fieldLabel} · ${rangeLabel.value}`,
    period: rangeLabel.value,
    metrics,
    chart,
    quadrant,
    note: isYield
      ? '收益率类指标口径：区间涨跌按收益率差值以 bp 计，波动率按日变动标准差年化。'
      : '指标口径：区间涨跌基于所选区间首末收盘价；年化指标按 252 个交易日换算；最大回撤基于区间内日频收盘价。',
    generatedAt: new Date().toLocaleString('zh-CN', { hour12: false }),
  }
}

async function onExport(command: string): Promise<void> {
  const asset = selectedAsset.value
  if (!asset || exporting.value) {
    return
  }
  exporting.value = true
  const tip = ElMessage({ message: '正在生成报告…', duration: 0 })
  try {
    const payload = await buildReportPayload()
    if (!payload) {
      return
    }
    const suffix = payload.metrics[0]?.hint ? `-${payload.metrics[0].hint}` : ''
    const filename = `${asset.name}-行情报告${suffix}`
    if (command === 'pdf') {
      await exportMarketReportPdf(payload, `${filename}.pdf`)
    } else {
      await exportMarketReportDocx(payload, `${filename}.docx`)
    }
    ElMessage.success('报告已导出')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '报告导出失败')
  } finally {
    tip.close()
    exporting.value = false
  }
}

async function loadAssets(): Promise<void> {
  assetLoading.value = true
  errorMessage.value = ''
  try {
    const response = await listMarketAssets()
    assets.value = response.items
    if (!assets.value.length) {
      errorMessage.value = '未在数据目录中找到行情文件'
      return
    }
    const preferred =
      assets.value.find((asset) => asset.name === props.initialAsset) ??
      assets.value.find((asset) => asset.name === '沪深300') ??
      assets.value[0]
    await selectAsset(preferred.name)
  } catch (error) {
    if (!isAbortError(error)) {
      errorMessage.value = error instanceof Error ? error.message : '行情数据加载失败'
    }
  } finally {
    assetLoading.value = false
  }
}

async function selectAsset(name: string): Promise<void> {
  if (selectedName.value === name && series.value) {
    return
  }
  selectedName.value = name
  loading.value = true
  errorMessage.value = ''
  seriesController?.abort()
  const controller = new AbortController()
  seriesController = controller
  try {
    const response = await getMarketSeries(name, controller.signal)
    series.value = response
  } catch (error) {
    if (!isAbortError(error)) {
      errorMessage.value = error instanceof Error ? error.message : '行情序列加载失败'
      series.value = null
    }
  } finally {
    if (seriesController === controller) {
      loading.value = false
    }
  }
}

function isComparable(asset: MarketAsset): boolean {
  return asset.field !== 'yield'
}

const compareFull = computed(() => compareNames.value.length >= MAX_COMPARE)

function onAssetClick(asset: MarketAsset): void {
  if (viewMode.value !== 'compare') {
    // 用户手动切换资产：清除异动选中与定位，避免旧标记残留在错误资产上。
    clearAlert()
    locateDate.value = ''
    void selectAsset(asset.name)
    return
  }
  if (!isComparable(asset)) {
    return
  }
  if (compareNames.value.includes(asset.name)) {
    compareNames.value = compareNames.value.filter((name) => name !== asset.name)
    return
  }
  if (compareNames.value.length >= MAX_COMPARE) {
    return
  }
  compareNames.value = [...compareNames.value, asset.name]
}

function currentDays(): number | null {
  return RANGE_OPTIONS.find((item) => item.value === range.value)?.days ?? null
}

async function loadCompare(): Promise<void> {
  if (compareNames.value.length < 2) {
    compareController?.abort()
    compareData.value = null
    compareError.value = ''
    compareLoading.value = false
    return
  }
  compareController?.abort()
  const controller = new AbortController()
  compareController = controller
  compareLoading.value = true
  compareError.value = ''
  try {
    const response = await getMarketCompare(compareNames.value, currentDays(), controller.signal)
    if (compareController !== controller) {
      return
    }
    compareData.value = response
  } catch (error) {
    if (isAbortError(error) || compareController !== controller) {
      return
    }
    compareData.value = null
    compareError.value = error instanceof Error ? error.message : '对比数据加载失败'
  } finally {
    if (compareController === controller) {
      compareLoading.value = false
    }
  }
}

async function loadRanking(): Promise<void> {
  rankingController?.abort()
  const controller = new AbortController()
  rankingController = controller
  rankingLoading.value = true
  rankingError.value = ''
  try {
    const response = await getMarketRanking(currentDays(), controller.signal)
    if (rankingController !== controller) {
      return
    }
    rankingData.value = response
  } catch (error) {
    if (isAbortError(error) || rankingController !== controller) {
      return
    }
    rankingData.value = null
    rankingError.value = error instanceof Error ? error.message : '排行数据加载失败'
  } finally {
    if (rankingController === controller) {
      rankingLoading.value = false
    }
  }
}

function onRankingSelect(name: string): void {
  clearAlert()
  locateDate.value = ''
  viewMode.value = 'single'
  void selectAsset(name)
}

watch(viewMode, (mode) => {
  if (mode === 'compare') {
    if (!compareNames.value.length && selectedName.value) {
      const defaults = [selectedName.value]
      for (const name of ['沪深300', '中证500', '标普500', 'COMEX黄金期货']) {
        if (defaults.length >= 2) {
          break
        }
        if (name !== selectedName.value && assets.value.some((asset) => asset.name === name)) {
          defaults.push(name)
        }
      }
      compareNames.value = defaults
    }
    void loadCompare()
    return
  }
  if (mode === 'ranking') {
    void loadRanking()
  }
})

watch(compareNames, () => {
  if (viewMode.value === 'compare') {
    void loadCompare()
  }
})

watch(range, () => {
  // 用户手动切换时间范围：取消异动定位窗口；若异动日期仍在新区间内，红色标记自动保留。
  locateDate.value = ''
  if (viewMode.value === 'compare') {
    void loadCompare()
  } else if (viewMode.value === 'ranking') {
    void loadRanking()
  }
})

const rangeLabel = computed(
  () => RANGE_OPTIONS.find((item) => item.value === range.value)?.label ?? '',
)

watch(
  () => props.initialAsset,
  (name) => {
    if (name && assets.value.some((asset) => asset.name === name) && name !== selectedName.value) {
      clearAlert()
      locateDate.value = ''
      viewMode.value = 'single'
      void selectAsset(name)
    }
  },
)

function scrollActiveIntoView(): void {
  const el = assetsScroll.value?.querySelector('.market-item--active') as HTMLElement | null
  el?.scrollIntoView({ block: 'nearest' })
}

/**
 * 异动联动核心：选中异动后切换到「行情走势」、加载目标资产、
 * 定位到触发日期并准备红色圆点标记。必须等待目标资产行情就绪后再定位，
 * 且用 locateSeq 令牌丢弃较早请求的结果，防止快速连点导致资产与图表错位。
 */
watch(
  selectedAlert,
  async (alert) => {
    if (!alert) {
      locateDate.value = ''
      return
    }
    const seq = ++locateSeq
    setLocate('locating', '')
    if (viewMode.value !== 'single') {
      viewMode.value = 'single'
    }
    if (alert.assetName !== selectedName.value || !series.value) {
      await selectAsset(alert.assetName)
      if (locateSeq !== seq) {
        return
      }
    }
    if (!series.value) {
      setLocate('load-error', errorMessage.value || '行情加载失败')
      locateDate.value = ''
      return
    }
    const index = series.value.points.findIndex((point) => point[0] === alert.triggerDate)
    if (index < 0) {
      setLocate('not-found', '未在该资产行情中找到异动发生日期，无法定位')
      locateDate.value = ''
      return
    }
    locateDate.value = alert.triggerDate
    setLocate('located', '')
    await nextTick()
    scrollActiveIntoView()
  },
  { flush: 'post' },
)

onMounted(() => {
  void loadAssets()
})
</script>

<template>
  <div class="market-view">
    <aside class="market-view__aside">
      <el-input
        v-model="keyword"
        class="market-view__search"
        placeholder="搜索名称或 Wind 代码"
        clearable
      />

      <div v-loading="assetLoading" class="market-view__assets">
        <div ref="assetsScroll" class="market-view__assets-scroll">
          <div v-for="group in filteredGroups" :key="group.category" class="market-group">
          <div class="market-group__title">
            <span>{{ group.category }}</span>
            <span class="market-group__count">{{ group.items.length }}</span>
          </div>
          <button
            v-for="asset in group.items"
            :key="asset.name"
            type="button"
            class="market-item"
            :class="{
              'market-item--active': viewMode !== 'compare' && asset.name === selectedName,
              'market-item--checked': viewMode === 'compare' && compareNames.includes(asset.name),
              'market-item--disabled': viewMode === 'compare' && !isComparable(asset),
            }"
            @click="onAssetClick(asset)"
          >
            <el-checkbox
              v-if="viewMode === 'compare'"
              class="market-item__check"
              :model-value="compareNames.includes(asset.name)"
              :disabled="!isComparable(asset) || (compareFull && !compareNames.includes(asset.name))"
            />
            <span class="market-item__name">{{ asset.name }}</span>
            <span class="market-item__meta">{{ asset.wind_code ?? asset.field }}</span>
          </button>
        </div>

          <el-empty
            v-if="!assetLoading && !filteredGroups.length"
            description="没有匹配的行情标的"
            :image-size="72"
          />
        </div>
      </div>
    </aside>

    <div class="market-view__content">
    <section class="market-view__main">
      <div class="market-view__header">
        <div class="market-view__title-block">
          <h2 class="market-view__title">
            <template v-if="viewMode === 'compare' && compareNames.length">
              {{ compareNames.join(' · ') }}
            </template>
            <template v-else-if="viewMode === 'ranking'">
              当前区间涨跌排行
            </template>
            <template v-else>
              {{ selectedAsset?.name ?? '行情走势' }}
            </template>
          </h2>
          <div class="market-view__subtitle">
            <template v-if="viewMode === 'single' && selectedAsset">
              <span>{{ selectedAsset.category }} · {{ selectedAsset.wind_code }}</span>
              <el-tag size="small" type="info" effect="plain">
                {{ selectedAsset.field === 'yield' ? '收益率' : '收盘价' }}
              </el-tag>
            </template>
            <template v-else-if="viewMode === 'compare' && compareNames.length">
              <span>{{ compareNames.length }} 个标的对比 · 共同起点 = 100</span>
            </template>
            <template v-else-if="viewMode === 'ranking'">
              <span>全部价格类标的 · 当前区间涨跌</span>
            </template>
          </div>
        </div>

        <div class="market-view__toolbar">
          <el-radio-group v-model="viewMode" size="small">
            <el-radio-button value="single">走势</el-radio-button>
            <el-radio-button value="compare">对比</el-radio-button>
            <el-radio-button value="ranking">排行</el-radio-button>
          </el-radio-group>

          <el-radio-group v-model="range" size="small">
            <el-radio-button v-for="option in RANGE_OPTIONS" :key="option.value" :value="option.value">
              {{ option.label }}
            </el-radio-button>
          </el-radio-group>

          <div v-if="viewMode === 'single' && stats" class="market-view__actions">
            <button
              type="button"
              class="market-view__icon"
              title="复制行情"
              aria-label="复制行情"
              @click="copyQuote"
            >
              <svg
                width="19"
                height="19"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="butt"
                stroke-linejoin="miter"
              >
                <rect x="9" y="9" width="11" height="11" />
                <path d="M15 4H4v11h5" />
              </svg>
            </button>

            <el-dropdown trigger="click" :disabled="exporting" @command="onExport">
              <button
                type="button"
                class="market-view__icon"
                title="导出报告（PDF / Word）"
                aria-label="导出报告"
                :disabled="exporting"
              >
                <svg
                  width="19"
                  height="19"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.6"
                  stroke-linecap="butt"
                  stroke-linejoin="miter"
                >
                  <path d="M5 3.5h9l5 5v12H5z" />
                  <path d="M14 3.5v5h5" />
                  <path d="M9 13h6M9 16.5h4" />
                </svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="pdf">导出 PDF 报告</el-dropdown-item>
                  <el-dropdown-item command="docx">导出 Word（DOCX）报告</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </div>
      </div>

      <div v-if="viewMode === 'single' && stats" class="market-stats">
        <div class="market-stat">
          <span class="market-stat__label">最新值</span>
          <span class="market-stat__value">{{ formatValue(stats.latest, stats.isYield) }}</span>
          <span class="market-stat__hint">{{ latestPoint?.[0] }}</span>
        </div>
        <div class="market-stat">
          <span class="market-stat__label">区间涨跌</span>
          <span class="market-stat__value" :class="stats.rising ? 'is-up' : 'is-down'">
            {{ stats.changeText }}
          </span>
          <span class="market-stat__hint">{{ stats.firstDate }} 起</span>
        </div>
        <div class="market-stat">
          <span class="market-stat__label">区间最高 / 最低</span>
          <span class="market-stat__value market-stat__value--small">
            {{ formatValue(stats.max, stats.isYield) }} / {{ formatValue(stats.min, stats.isYield) }}
          </span>
          <span class="market-stat__hint">样本 {{ stats.count }} 条</span>
        </div>
        <div class="market-stat">
          <span class="market-stat__label">数据区间</span>
          <span class="market-stat__value market-stat__value--small">
            <span>{{ selectedAsset?.start_date }}</span> <wbr />至 <span>{{ selectedAsset?.end_date }}</span>
          </span>
          <span class="market-stat__hint">共 {{ selectedAsset?.row_count }} 条</span>
        </div>
        <div v-for="card in extraCards" :key="card.label" class="market-stat">
          <span class="market-stat__label">
            {{ card.label }}
            <InfoTip v-if="card.tip" :text="card.tip" />
          </span>
          <span
            class="market-stat__value"
            :class="card.tone ? (card.tone === 'up' ? 'is-up' : 'is-down') : ''"
          >
            {{ card.value }}
          </span>
          <span v-if="card.hint" class="market-stat__hint">{{ card.hint }}</span>
        </div>
      </div>

      <el-alert
        v-if="errorMessage"
        class="market-view__alert"
        :title="errorMessage"
        type="error"
        :closable="false"
        show-icon
      />

      <template v-if="viewMode === 'single'">
        <div ref="chartWrap" v-loading="loading" class="market-view__chart">
          <MarketLineChart
            v-if="visiblePoints.length"
            :points="visiblePoints"
            :field="series?.field ?? 'close'"
            :alert-marker="alertMarkerPoint"
          />
          <el-empty
            v-else-if="!loading && !errorMessage"
            description="选择左侧标的后展示走势"
            :image-size="90"
          />
        </div>

        <div ref="quadrantWrap">
          <StateQuadrantPanel
            v-if="visiblePoints.length > 60"
            :points="visiblePoints"
            :asset-name="selectedAsset?.name ?? ''"
            :range-label="rangeLabel"
            :field="series?.field ?? 'close'"
          />
        </div>
      </template>

      <template v-else-if="viewMode === 'compare'">
        <p class="market-view__hint">
          在左侧勾选 2–{{ MAX_COMPARE }} 个标的，统一换算到共同起点 = 100 对比涨跌（已选
          {{ compareNames.length }}/{{ MAX_COMPARE }}）
        </p>

        <el-alert
          v-if="compareError"
          :title="compareError"
          type="error"
          :closable="false"
          show-icon
        />

        <div v-loading="compareLoading" class="market-view__chart">
          <MarketCompareChart
            v-if="compareData && compareData.items.length"
            :dates="compareData.dates"
            :items="compareData.items"
          />
          <el-empty
            v-else-if="!compareLoading && !compareError"
            description="勾选至少 2 个标的开始对比"
            :image-size="90"
          />
        </div>
      </template>

      <template v-else>
        <p class="market-view__hint">
          当前区间全部价格类标的涨跌排行
          <span v-if="rankingData?.start_date">
            · {{ rankingData.start_date }} ~ {{ rankingData.end_date }}
          </span>
          · 点击任意行切换到该标的走势
        </p>

        <el-alert
          v-if="rankingError"
          :title="rankingError"
          type="error"
          :closable="false"
          show-icon
        />

        <div v-loading="rankingLoading" class="market-view__chart">
          <MarketRankingChart
            v-if="rankingData && rankingData.items.length"
            :items="rankingData.items"
            :selected-name="selectedName"
            @select="onRankingSelect"
          />
          <el-empty
            v-else-if="!rankingLoading && !rankingError"
            description="当前区间暂无可排行标的"
            :image-size="90"
          />
        </div>
      </template>

    </section>
    </div>
  </div>
</template>

<style scoped>
.market-view {
  display: flex;
  gap: 16px;
  align-items: stretch;
}

.market-view__content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.market-view__aside {
  flex: 0 0 240px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border-radius: 10px;
  background: var(--bg-panel);
  box-shadow: var(--shadow-panel);
}

.market-view__assets {
  position: relative;
  flex: 1;
  min-height: 0;
}

.market-view__assets-scroll {
  position: absolute;
  inset: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.market-group {
  margin-bottom: 14px;
}

.market-group__title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-muted);
}

.market-group__count {
  font-weight: 400;
}

.market-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 7px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-primary);
  font-size: 15px;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.market-item:hover {
  background: var(--bg-hover);
}

.market-item--active {
  background: var(--select-bg);
  box-shadow: inset 2px 0 0 var(--select-border);
  color: var(--select-text);
  font-weight: 600;
}

.market-item--checked {
  background: var(--select-bg);
  color: var(--select-text);
}

.market-item--disabled {
  color: var(--text-faint);
  cursor: not-allowed;
}

.market-item__check {
  pointer-events: none;
  margin-right: 2px;
  height: 16px;
}

.market-item__name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-item__meta {
  font-size: 13px;
  color: var(--text-faint);
}

.market-view__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 20px;
  border-radius: 10px;
  background: var(--bg-panel);
  box-shadow: var(--shadow-panel);
}

.market-view__header {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 12px;
}

.market-view__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.market-view__hint {
  margin: 0;
  font-size: 13px;
  color: var(--text-muted);
}

.market-view__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.market-view__icon {
  display: grid;
  place-items: center;
  padding: 5px;
  border: 0;
  border-radius: 2px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease;
}

.market-view__icon:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.market-view__icon:disabled {
  color: var(--text-faint);
  cursor: progress;
}

.market-view__title {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  color: var(--text-primary);
}

.market-view__subtitle {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  font-size: 13px;
  color: var(--text-muted);
}

.market-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.market-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-panel-2);
}

.market-stat__label {
  font-size: 13px;
  color: var(--text-muted);
}

.market-stat__value {
  font-size: 22px;
  font-weight: 600;
  color: var(--text-primary);
}

.market-stat__value--small {
  font-size: 14px;
}

.market-stat__hint {
  font-size: 13px;
  color: var(--text-faint);
}

.is-up {
  color: var(--up);
}

.is-down {
  color: var(--down);
}

.market-view__chart {
  min-height: 360px;
}

@media (max-width: 900px) {
  .market-view {
    flex-direction: column;
  }

  /* 窄屏优先展示行情图，资产列表下移到图表之后 */
  .market-view__content {
    order: 1;
  }

  .market-view__aside {
    flex: none;
    order: 2;
  }

  .market-view__assets {
    flex: none;
    height: 240px;
  }
}
</style>
