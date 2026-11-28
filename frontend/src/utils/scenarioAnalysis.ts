/**
 * 规则型历史情境分析（前端派生计算）。
 * 仅使用后端返回的真实历史价格序列，不包含任何虚构或模型预测结果。
 * 分类规则透明可复现：滚动 40 日收益方向 × 滚动 40 日年化波动率相对历史中位数。
 */

import { dailyReturns, validPoints, type Point } from '@/utils/marketOverview'

export type ScenarioKey = 'up-low' | 'up-high' | 'down-low' | 'down-high'

export const SCENARIO_WINDOW = 40
export const TRADING_DAYS = 252
/** 计算扩展中位数阈值所需的最少历史波动率样本 */
export const MIN_THRESHOLD_SAMPLES = 60
/** 统计情境表现所需的最少同日收益样本 */
export const MIN_SCENARIO_SAMPLES = 20

export const SCENARIO_META: Record<
  ScenarioKey,
  { label: string; trend: 'up' | 'down'; level: 'low' | 'high' }
> = {
  'up-low': { label: '上涨 · 低波动', trend: 'up', level: 'low' },
  'up-high': { label: '上涨 · 高波动', trend: 'up', level: 'high' },
  'down-low': { label: '下跌 · 低波动', trend: 'down', level: 'low' },
  'down-high': { label: '下跌 · 高波动', trend: 'down', level: 'high' },
}

export const SCENARIO_KEYS: ScenarioKey[] = ['up-low', 'up-high', 'down-low', 'down-high']

export interface ScenarioPoint {
  date: string
  price: number
  /** 滚动 40 日收益率 R(t) = P(t) / P(t-40) - 1 */
  ret: number
  /** 滚动 40 日年化波动率：日收益标准差 × √252 */
  vol: number
  /** 截至前一交易日的扩展历史波动率中位数，样本不足时为 null */
  threshold: number | null
  /** 情境标签；零收益、阈值样本不足或数据缺失时为 null */
  scenario: ScenarioKey | null
}

export interface ScenarioEvent {
  key: ScenarioKey
  start: string
  end: string
  days: number
}

export interface ScenarioSummary {
  key: ScenarioKey
  label: string
  dayCount: number
  share: number
  eventCount: number
  avgDuration: number
  maxDuration: number
}

export interface AssetScenarioPerformance {
  name: string
  samples: number
  sufficient: boolean
  avgDailyReturn: number | null
  dailyVolatility: number | null
  positiveRatio: number | null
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

export function median(values: number[]): number | null {
  const list = values.filter((item) => Number.isFinite(item))
  if (!list.length) {
    return null
  }
  const sorted = [...list].sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle]
}

/** 滚动 window 日收益率序列 */
export function rollingReturnSeries(points: Point[] | undefined | null, window = SCENARIO_WINDOW): Point[] {
  const list = validPoints(points)
  if (list.length <= window) {
    return []
  }
  const result: Point[] = []
  for (let index = window; index < list.length; index += 1) {
    const base = list[index - window][1]
    if (base === 0) {
      continue
    }
    result.push([list[index][0], list[index][1] / base - 1])
  }
  return result
}

/** 滚动 window 日年化波动率序列 */
export function rollingVolatilitySeries(
  points: Point[] | undefined | null,
  window = SCENARIO_WINDOW,
): Point[] {
  const list = validPoints(points)
  if (list.length <= window) {
    return []
  }
  const result: Point[] = []
  for (let index = window; index < list.length; index += 1) {
    const slice = list.slice(index - window, index + 1)
    const deviation = standardDeviation(dailyReturns(slice))
    if (deviation === null) {
      continue
    }
    result.push([list[index][0], deviation * Math.sqrt(TRADING_DAYS)])
  }
  return result
}

/**
 * 情境分类规则：
 * - 收益率为 0：方向不明确，不生成标签；
 * - 波动率阈值样本不足：不生成标签；
 * - 波动率 ≥ 阈值记为高波动，否则为低波动（阈值来自截至前一交易日的扩展中位数）。
 */
export function classifyScenario(
  ret: number,
  vol: number,
  threshold: number | null,
): ScenarioKey | null {
  if (!Number.isFinite(ret) || !Number.isFinite(vol)) {
    return null
  }
  if (ret === 0 || threshold === null || !Number.isFinite(threshold) || threshold <= 0) {
    return null
  }
  const up = ret > 0
  const high = vol >= threshold
  if (up) {
    return high ? 'up-high' : 'up-low'
  }
  return high ? 'down-high' : 'down-low'
}

/**
 * 计算逐日情境序列。
 * 阈值使用截至前一交易日的已实现波动率扩展中位数，避免使用未来数据；
 * 前 MIN_THRESHOLD_SAMPLES 个波动率样本只用于建立阈值，不产生情境标签。
 */
export function computeScenarioSeries(
  points: Point[] | undefined | null,
  window = SCENARIO_WINDOW,
  minThresholdSamples = MIN_THRESHOLD_SAMPLES,
): ScenarioPoint[] {
  const list = validPoints(points).filter((point) => point[1] > 0)
  if (list.length <= window + 1) {
    return []
  }

  const result: ScenarioPoint[] = []
  const realizedVols: number[] = []

  for (let index = window; index < list.length; index += 1) {
    const base = list[index - window][1]
    const price = list[index][1]
    if (base === 0) {
      continue
    }
    const ret = price / base - 1
    const deviation = standardDeviation(dailyReturns(list.slice(index - window, index + 1)))
    if (deviation === null) {
      continue
    }
    const vol = deviation * Math.sqrt(TRADING_DAYS)
    const threshold =
      realizedVols.length >= minThresholdSamples ? median(realizedVols) : null
    result.push({
      date: list[index][0],
      price,
      ret,
      vol,
      threshold,
      scenario: classifyScenario(ret, vol, threshold),
    })
    realizedVols.push(vol)
  }

  return result
}

/** 连续相同情境合并为事件；未分类交易日会中断事件 */
export function scenarioEvents(series: ScenarioPoint[]): ScenarioEvent[] {
  const events: ScenarioEvent[] = []
  let current: ScenarioEvent | null = null
  for (const point of series) {
    if (!point.scenario) {
      if (current) {
        events.push(current)
        current = null
      }
      continue
    }
    if (current && current.key === point.scenario) {
      current.end = point.date
      current.days += 1
      continue
    }
    if (current) {
      events.push(current)
    }
    current = { key: point.scenario, start: point.date, end: point.date, days: 1 }
  }
  if (current) {
    events.push(current)
  }
  return events
}

/** 四种情境的交易日占比、事件数与持续时间 */
export function summarizeScenarios(series: ScenarioPoint[]): ScenarioSummary[] {
  const classified = series.filter((point) => point.scenario !== null)
  const total = classified.length
  const events = scenarioEvents(series)

  return SCENARIO_KEYS.map((key) => {
    const dayCount = classified.filter((point) => point.scenario === key).length
    const keyEvents = events.filter((event) => event.key === key)
    const eventCount = keyEvents.length
    const totalDays = keyEvents.reduce((sum, event) => sum + event.days, 0)
    const maxDuration = keyEvents.reduce((best, event) => Math.max(best, event.days), 0)
    return {
      key,
      label: SCENARIO_META[key].label,
      dayCount,
      share: total === 0 ? 0 : dayCount / total,
      eventCount,
      avgDuration: eventCount === 0 ? 0 : totalDays / eventCount,
      maxDuration,
    }
  })
}

function returnsByDate(points: Point[] | undefined | null): Map<string, number> {
  const list = validPoints(points)
  const map = new Map<string, number>()
  for (let index = 1; index < list.length; index += 1) {
    const previous = list[index - 1][1]
    if (previous !== 0) {
      map.set(list[index][0], list[index][1] / previous - 1)
    }
  }
  return map
}

/**
 * 指定情境下资产的同日收益统计。
 * 属于事后描述性分析：使用情境标签当日的资产日收益，不构成未来收益预测。
 */
export function scenarioPerformance(
  name: string,
  assetPoints: Point[] | undefined | null,
  series: ScenarioPoint[],
  key: ScenarioKey,
  minSamples = MIN_SCENARIO_SAMPLES,
): AssetScenarioPerformance {
  const map = returnsByDate(assetPoints)
  const values: number[] = []
  for (const point of series) {
    if (point.scenario !== key) {
      continue
    }
    const value = map.get(point.date)
    if (value !== undefined && Number.isFinite(value)) {
      values.push(value)
    }
  }

  if (values.length < minSamples) {
    return {
      name,
      samples: values.length,
      sufficient: false,
      avgDailyReturn: null,
      dailyVolatility: null,
      positiveRatio: null,
    }
  }

  const average = values.reduce((sum, item) => sum + item, 0) / values.length
  const deviation = standardDeviation(values)
  const positive = values.filter((item) => item > 0).length
  return {
    name,
    samples: values.length,
    sufficient: true,
    avgDailyReturn: average,
    dailyVolatility: deviation,
    positiveRatio: positive / values.length,
  }
}
