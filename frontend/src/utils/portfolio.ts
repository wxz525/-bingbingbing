/**
 * 轻量级投资组合研究的前端派生计算。
 * 仅使用后端返回的真实历史价格序列，固定目标权重、日度再平衡、暂不考虑交易成本。
 * 所有结果均为历史模拟，不构成投资建议或未来收益预测。
 */

import { correlation, dailyReturns, validPoints, type Point } from '@/utils/marketOverview'

export const TRADING_DAYS = 252
export const MIN_PORTFOLIO_ASSETS = 2
export const MAX_PORTFOLIO_ASSETS = 8
export const MIN_COMMON_DATES = 30

export interface PortfolioWeight {
  name: string
  /** 百分比权重，0–100 */
  weight: number
}

export interface EligibilityInput {
  name: string
  category: string
  field: string
}

export interface AssetEligibility {
  eligible: boolean
  reason: string
  caveat: string
}

export function assetEligibility(asset: EligibilityInput): AssetEligibility {
  if (asset.field !== 'close') {
    return {
      eligible: false,
      reason: '收益率 / 利率序列，不能作为资产投资收益序列',
      caveat: '国债到期收益率变化不等于债券投资回报',
    }
  }
  if (asset.category === '外汇') {
    return {
      eligible: false,
      reason: '汇率或美元指数价格序列，暂不作为可直接投资的资产',
      caveat: '跨币种统一计价需额外汇率历史数据',
    }
  }
  if (asset.category === '中国权益' || asset.category === '全球权益') {
    return {
      eligible: true,
      reason: '价格指数序列可用于模拟',
      caveat: '价格指数模拟，不含分红，且不能直接交易该指数',
    }
  }
  if (asset.category === '大宗商品') {
    return {
      eligible: true,
      reason: '商品价格序列可用于模拟',
      caveat: '期货连续合约、换月与复权口径尚未核验，不等同真实期货收益',
    }
  }
  return {
    eligible: true,
    reason: '价格序列可用于模拟',
    caveat: '数据口径需结合资产说明理解',
  }
}

function roundWeight(value: number): number {
  return Math.round(value * 100) / 100
}

/** 等权分配，合计严格为 100 */
export function equalWeights(names: string[]): PortfolioWeight[] {
  if (!names.length) {
    return []
  }
  const base = roundWeight(100 / names.length)
  const weights = names.map((name) => ({ name, weight: base }))
  const total = weights.reduce((sum, item) => sum + item.weight, 0)
  weights[weights.length - 1].weight = roundWeight(weights[weights.length - 1].weight + (100 - total))
  return weights
}

export interface WeightValidation {
  valid: boolean
  total: number
  message: string
}

export function validatePortfolio(
  items: PortfolioWeight[],
  min = MIN_PORTFOLIO_ASSETS,
  max = MAX_PORTFOLIO_ASSETS,
): WeightValidation {
  const total = roundWeight(items.reduce((sum, item) => sum + (Number.isFinite(item.weight) ? item.weight : 0), 0))
  if (items.length < min) {
    return { valid: false, total, message: `至少选择 ${min} 个资产` }
  }
  if (items.length > max) {
    return { valid: false, total, message: `最多选择 ${max} 个资产` }
  }
  if (items.some((item) => !Number.isFinite(item.weight) || item.weight < 0)) {
    return { valid: false, total, message: '权重需为不小于 0 的数值' }
  }
  if (items.some((item) => item.weight > 100)) {
    return { valid: false, total, message: '单项权重不能超过 100%' }
  }
  if (Math.abs(total - 100) > 0.01) {
    return {
      valid: false,
      total,
      message: `权重合计需为 100%，当前为 ${total.toFixed(2)}%`,
    }
  }
  return { valid: true, total, message: '权重合计 100%' }
}

export interface PriceSeriesInput {
  name: string
  points: Point[]
}

export interface AlignedPrices {
  dates: string[]
  prices: Record<string, number[]>
}

/**
 * 统一日期对齐：只保留所有资产都存在有效价格的交易日。
 * 缺失交易日直接剔除，不视为零收益。
 */
export function alignPrices(
  seriesList: PriceSeriesInput[],
  minDates = MIN_COMMON_DATES,
): AlignedPrices | null {
  if (seriesList.length < 2) {
    return null
  }
  const maps = seriesList.map((item) => {
    const map = new Map<string, number>()
    for (const [date, value] of validPoints(item.points)) {
      if (value > 0) {
        map.set(date, value)
      }
    }
    return { name: item.name, map }
  })

  const dates = [...maps[0].map.keys()]
    .filter((date) => maps.every((entry) => entry.map.has(date)))
    .sort()

  if (dates.length < minDates) {
    return null
  }

  const prices: Record<string, number[]> = {}
  for (const entry of maps) {
    prices[entry.name] = dates.map((date) => entry.map.get(date) as number)
  }
  return { dates, prices }
}

export interface PortfolioResult {
  dates: string[]
  weights: PortfolioWeight[]
  /** 组合净值，起点为 1 */
  values: number[]
  /** 基准净值，起点为 1；无基准时为 null */
  benchmarkValues: number[] | null
  cumulativeReturn: number
  annualizedVolatility: number | null
  maxDrawdown: number
  maxDrawdownPeakDate: string
  maxDrawdownTroughDate: string
  benchmarkReturn: number | null
  startDate: string
  endDate: string
  tradingDays: number
}

function standardDeviation(values: number[]): number | null {
  if (values.length < 2) {
    return null
  }
  const mean = values.reduce((sum, item) => sum + item, 0) / values.length
  const variance =
    values.reduce((sum, item) => sum + (item - mean) ** 2, 0) / (values.length - 1)
  return Math.sqrt(variance)
}

function cumulativeFromReturns(returns: number[]): number[] {
  const values = [1]
  let net = 1
  for (const value of returns) {
    net *= 1 + value
    values.push(net)
  }
  return values
}

function drawdownOf(values: number[], dates: string[]): {
  value: number
  peakDate: string
  troughDate: string
} {
  if (!values.length) {
    return { value: 0, peakDate: '', troughDate: '' }
  }
  let peak = values[0]
  let peakIndex = 0
  let worst = 0
  let worstPeak = 0
  let worstTrough = 0
  for (let index = 1; index < values.length; index += 1) {
    if (values[index] > peak) {
      peak = values[index]
      peakIndex = index
    }
    const drawdown = peak === 0 ? 0 : values[index] / peak - 1
    if (drawdown < worst) {
      worst = drawdown
      worstPeak = peakIndex
      worstTrough = index
    }
  }
  return {
    value: worst,
    peakDate: dates[worstPeak] ?? '',
    troughDate: dates[worstTrough] ?? '',
  }
}

/**
 * 固定目标权重、日度再平衡的历史模拟：
 * r(p,t) = Σ w(i) × r(i,t)；R(p,t) = Π(1 + r(p,t)) - 1。
 * 年化波动率 = 组合日收益标准差 × √252；最大回撤 = 净值相对历史最高净值的最大跌幅。
 */
export function computePortfolio(
  aligned: AlignedPrices,
  weights: PortfolioWeight[],
  benchmarkName?: string | null,
): PortfolioResult | null {
  if (weights.length < 2 || aligned.dates.length < 2) {
    return null
  }
  const count = aligned.dates.length
  const series = weights.map((item) => {
    const prices = aligned.prices[item.name]
    return prices && prices.length === count ? prices : null
  })
  if (series.some((item) => item === null)) {
    return null
  }

  const total = weights.reduce((sum, item) => sum + item.weight, 0)
  if (Math.abs(total - 100) > 0.01) {
    return null
  }
  const normalized = weights.map((item) => ({ name: item.name, weight: item.weight / 100 }))

  const portfolioReturns: number[] = []
  for (let index = 1; index < count; index += 1) {
    let value = 0
    for (let assetIndex = 0; assetIndex < normalized.length; assetIndex += 1) {
      const prices = series[assetIndex] as number[]
      const previous = prices[index - 1]
      const current = prices[index]
      if (previous <= 0 || !Number.isFinite(current)) {
        return null
      }
      value += normalized[assetIndex].weight * (current / previous - 1)
    }
    portfolioReturns.push(value)
  }

  const values = cumulativeFromReturns(portfolioReturns)
  const deviation = standardDeviation(portfolioReturns)
  const drawdown = drawdownOf(values, aligned.dates)

  let benchmarkValues: number[] | null = null
  let benchmarkReturn: number | null = null
  if (benchmarkName) {
    const benchmark = aligned.prices[benchmarkName]
    if (benchmark && benchmark.length === count && benchmark[0] > 0) {
      benchmarkValues = benchmark.map((price) => price / benchmark[0])
      benchmarkReturn = benchmark[count - 1] / benchmark[0] - 1
    }
  }

  return {
    dates: aligned.dates,
    weights: weights.map((item) => ({ ...item })),
    values,
    benchmarkValues,
    cumulativeReturn: values[values.length - 1] - 1,
    annualizedVolatility: deviation === null ? null : deviation * Math.sqrt(TRADING_DAYS),
    maxDrawdown: drawdown.value,
    maxDrawdownPeakDate: drawdown.peakDate,
    maxDrawdownTroughDate: drawdown.troughDate,
    benchmarkReturn,
    startDate: aligned.dates[0],
    endDate: aligned.dates[count - 1],
    tradingDays: count,
  }
}

export interface AssetPerformance {
  name: string
  weight: number
  cumulativeReturn: number
  annualizedVolatility: number | null
}

export function assetPerformance(
  aligned: AlignedPrices,
  weights: PortfolioWeight[],
): AssetPerformance[] {
  return weights.map((item) => {
    const prices = aligned.prices[item.name] ?? []
    if (prices.length < 2 || prices[0] <= 0) {
      return { name: item.name, weight: item.weight, cumulativeReturn: 0, annualizedVolatility: null }
    }
    const returns = dailyReturns(prices.map((price, index) => [aligned.dates[index], price] as Point))
    const deviation = standardDeviation(returns)
    return {
      name: item.name,
      weight: item.weight,
      cumulativeReturn: prices[prices.length - 1] / prices[0] - 1,
      annualizedVolatility: deviation === null ? null : deviation * Math.sqrt(TRADING_DAYS),
    }
  })
}

/** 组合内部相关性（与组合收益使用同一批对齐日期） */
export function portfolioCorrelation(aligned: AlignedPrices, names: string[]): number[][] {
  const returns = names.map((name) => {
    const prices = aligned.prices[name] ?? []
    return dailyReturns(prices.map((price, index) => [aligned.dates[index], price] as Point))
  })
  return names.map((_, row) =>
    names.map((__, col) => {
      if (row === col) {
        return 1
      }
      const value = correlation(returns[row], returns[col])
      return value === null ? Number.NaN : value
    }),
  )
}

/** 按自然日截取价格序列（用于时间范围切换） */
export function slicePointsByDays(points: Point[], days: number | null): Point[] {
  const list = validPoints(points)
  if (days === null || !list.length) {
    return list
  }
  const lastDate = Date.parse(list[list.length - 1][0])
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const index = list.findIndex((point) => Date.parse(point[0]) >= cutoff)
  return index <= 0 ? list : list.slice(index)
}
