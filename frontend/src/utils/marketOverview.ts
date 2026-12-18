/**
 * 市场总览的前端派生计算。
 * 全部基于后端返回的真实历史序列（收盘价或国债收益率），不包含任何虚构数据。
 * 派生结果仅描述历史行情的统计特征，不代表市场状态模型结论。
 */

export type Point = [string, number]

/** 行情资产分类展示顺序：市场总览左侧导航与市场监控行情走势共用，保证两处顺序一致。 */
export const MARKET_CATEGORY_ORDER = [
  '中国权益',
  '全球权益',
  '大宗商品',
  '外汇',
  '全球债券',
  '另类',
] as const

const TRADING_DAYS = 252

export interface PeriodStats {
  firstDate: string
  lastDate: string
  first: number
  last: number
  change: number
  changePct: number | null
  max: number
  min: number
  count: number
}

export function validPoints(points: Point[] | undefined | null): Point[] {
  if (!points) {
    return []
  }
  return points.filter(
    (point) =>
      Array.isArray(point) &&
      typeof point[0] === 'string' &&
      typeof point[1] === 'number' &&
      Number.isFinite(point[1]),
  )
}

export function periodStats(points: Point[] | undefined | null): PeriodStats | null {
  const list = validPoints(points)
  if (list.length < 2) {
    return null
  }
  const first = list[0]
  const last = list[list.length - 1]
  let max = Number.NEGATIVE_INFINITY
  let min = Number.POSITIVE_INFINITY
  for (const [, value] of list) {
    max = Math.max(max, value)
    min = Math.min(min, value)
  }
  return {
    firstDate: first[0],
    lastDate: last[0],
    first: first[1],
    last: last[1],
    change: last[1] - first[1],
    changePct: first[1] === 0 ? null : last[1] / first[1] - 1,
    max,
    min,
    count: list.length,
  }
}

export function dailyReturns(points: Point[] | undefined | null): number[] {
  const list = validPoints(points)
  const returns: number[] = []
  for (let index = 1; index < list.length; index += 1) {
    const previous = list[index - 1][1]
    if (previous !== 0) {
      returns.push(list[index][1] / previous - 1)
    }
  }
  return returns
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

/** 年化波动率：日收益标准差 × √252 */
export function annualizedVolatility(points: Point[] | undefined | null): number | null {
  const returns = dailyReturns(points)
  if (returns.length < 20) {
    return null
  }
  const deviation = standardDeviation(returns)
  return deviation === null ? null : deviation * Math.sqrt(TRADING_DAYS)
}

export interface DrawdownResult {
  value: number
  peakDate: string
  troughDate: string
}

export function maxDrawdown(points: Point[] | undefined | null): DrawdownResult | null {
  const list = validPoints(points)
  if (list.length < 2) {
    return null
  }
  let peak = list[0][1]
  let peakIndex = 0
  let worst = 0
  let worstPeak = 0
  let worstTrough = 0
  for (let index = 1; index < list.length; index += 1) {
    const value = list[index][1]
    if (value > peak) {
      peak = value
      peakIndex = index
    }
    const drawdown = peak === 0 ? 0 : value / peak - 1
    if (drawdown < worst) {
      worst = drawdown
      worstPeak = peakIndex
      worstTrough = index
    }
  }
  return {
    value: worst,
    peakDate: list[worstPeak][0],
    troughDate: list[worstTrough][0],
  }
}

export interface StateSample {
  date: string
  changePct: number
  volatility: number
}

/**
 * 市场状态轨迹：以滚动窗口计算区间涨跌幅与年化波动率，
 * 用于「趋势 × 波动」象限中的历史位置分布。
 */
export function rollingStateSamples(
  points: Point[] | undefined | null,
  window = 60,
  step = 5,
): StateSample[] {
  const list = validPoints(points)
  if (list.length < window + 1) {
    return []
  }
  const samples: StateSample[] = []
  for (let end = window; end < list.length; end += step) {
    const slice = list.slice(end - window, end + 1)
    const stats = periodStats(slice)
    const volatility = annualizedVolatility(slice)
    if (!stats || stats.changePct === null || volatility === null) {
      continue
    }
    samples.push({
      date: slice[slice.length - 1][0],
      changePct: stats.changePct,
      volatility,
    })
  }
  return samples
}

export interface AlignedSeries {
  dates: string[]
  returns: Record<string, number[]>
}

/**
 * 按共同交易日对齐。价格计算收益率，收益率水平计算基点变化。
 * 任一条序列缺失的交易日会被剔除，保证相关性计算口径一致。
 */
export function alignReturns(
  seriesList: { name: string; points: Point[]; yieldSeries?: boolean }[],
  minSamples = 20,
): AlignedSeries | null {
  if (seriesList.length < 2) {
    return null
  }
  const maps = seriesList.map((item) => {
    const map = new Map<string, number>()
    for (const [date, value] of validPoints(item.points)) {
      map.set(date, value)
    }
    return { name: item.name, map, yieldSeries: item.yieldSeries }
  })

  const commonDates = [...maps[0].map.keys()]
    .filter((date) => maps.every((entry) => entry.map.has(date)))
    .sort()

  if (commonDates.length < 2) {
    return null
  }

  const returns: Record<string, number[]> = {}
  for (const entry of maps) {
    returns[entry.name] = []
  }

  const alignedDates: string[] = []
  for (let index = 1; index < commonDates.length; index += 1) {
    const previousDate = commonDates[index - 1]
    const currentDate = commonDates[index]
    const row: Record<string, number> = {}
    let complete = true
    for (const entry of maps) {
      const previous = entry.map.get(previousDate) as number
      const current = entry.map.get(currentDate) as number
      if ((!entry.yieldSeries && previous === 0) || !Number.isFinite(previous) || !Number.isFinite(current)) {
        complete = false
        break
      }
      // Yield levels are expressed in percentage points. Compare their changes in bp.
      row[entry.name] = entry.yieldSeries ? (current - previous) * 100 : current / previous - 1
    }
    if (!complete) {
      continue
    }
    for (const entry of maps) {
      returns[entry.name].push(row[entry.name])
    }
    alignedDates.push(currentDate)
  }

  const sampleCount = returns[maps[0].name]?.length ?? 0
  if (sampleCount < minSamples) {
    return null
  }
  return { dates: alignedDates, returns }
}

export function correlation(valuesA: number[], valuesB: number[]): number | null {
  const length = Math.min(valuesA.length, valuesB.length)
  if (length < 20) {
    return null
  }
  const a = valuesA.slice(0, length)
  const b = valuesB.slice(0, length)
  const meanA = a.reduce((sum, item) => sum + item, 0) / length
  const meanB = b.reduce((sum, item) => sum + item, 0) / length
  let covariance = 0
  let varianceA = 0
  let varianceB = 0
  for (let index = 0; index < length; index += 1) {
    const deltaA = a[index] - meanA
    const deltaB = b[index] - meanB
    covariance += deltaA * deltaB
    varianceA += deltaA * deltaA
    varianceB += deltaB * deltaB
  }
  if (varianceA === 0 || varianceB === 0) {
    return null
  }
  const value = covariance / Math.sqrt(varianceA * varianceB)
  return Number.isFinite(value) ? Math.max(-1, Math.min(1, value)) : null
}

export interface PairCorrelation {
  a: string
  b: string
  value: number
}

/** 资产两两相关性，按绝对值从强到弱排序 */
export function pairwiseCorrelations(aligned: AlignedSeries): PairCorrelation[] {
  const names = Object.keys(aligned.returns)
  const pairs: PairCorrelation[] = []
  for (let i = 0; i < names.length; i += 1) {
    for (let j = i + 1; j < names.length; j += 1) {
      const value = correlation(aligned.returns[names[i]], aligned.returns[names[j]])
      if (value !== null) {
        pairs.push({ a: names[i], b: names[j], value })
      }
    }
  }
  return pairs.sort((left, right) => Math.abs(right.value) - Math.abs(left.value))
}

/** 当前值在历史样本中的分位（0–100） */
export function historicalPercentile(value: number, sample: number[]): number | null {
  const list = sample.filter((item) => Number.isFinite(item))
  if (list.length < 20 || !Number.isFinite(value)) {
    return null
  }
  const below = list.filter((item) => item <= value).length
  return (below / list.length) * 100
}

export function volatilityLevel(
  percentile: number | null,
): { label: string; tone: 'normal' | 'watch' | 'elevated' | 'high' } {
  if (percentile === null) {
    return { label: '样本不足', tone: 'normal' }
  }
  if (percentile >= 90) {
    return { label: '高位', tone: 'high' }
  }
  if (percentile >= 75) {
    return { label: '偏高', tone: 'elevated' }
  }
  if (percentile >= 50) {
    return { label: '中性偏高', tone: 'watch' }
  }
  return { label: '正常', tone: 'normal' }
}

/** 滚动波动率序列，用于首页/风险监测的派生波动率曲线 */
export function rollingVolatility(
  points: Point[] | undefined | null,
  window = 20,
): Point[] {
  const list = validPoints(points)
  if (list.length <= window) {
    return []
  }
  const result: Point[] = []
  for (let end = window; end < list.length; end += 1) {
    const slice = list.slice(end - window, end + 1)
    const volatility = annualizedVolatility(slice)
    if (volatility !== null) {
      result.push([list[end][0], volatility])
    }
  }
  return result
}
