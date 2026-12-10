import { computed, ref } from 'vue'

import { getMarketSeries } from '@/api/market'
import type { MarketSeries } from '@/types/market'
import { isAbortError } from '@/utils/format'
import {
  annualizedVolatility,
  maxDrawdown,
  rollingVolatility,
  validPoints,
  type Point,
} from '@/utils/marketOverview'

/**
 * 滚动波动率风险监测：提取自 RiskMonitorView，供风险监测页与市场异动悬浮窗共享。
 * 模块级单例：10 个核心资产的行情与异动事件只加载一次，避免重复请求与口径漂移。
 * 算法、阈值与排序规则与原 RiskMonitorView 完全一致，仅做复用，不改变计算口径。
 */

export interface RiskAsset {
  name: string
  category: string
  windCode: string | null
  lastDate: string
  currentVol: number | null
  percentile: number | null
  medianVol: number | null
  threshold: number | null
  drawdown: number | null
  volSeries: Point[]
}

export type RiskLevel = 'watch' | 'elevated' | 'high'

export interface RiskEventPoint {
  date: string
  value: number
  ratio: number
}

export interface RiskEvent {
  id: string
  asset: string
  category: string
  level: RiskLevel
  startDate: string
  endDate: string
  days: number
  peakDate: string
  peakValue: number
  threshold: number
  points: RiskEventPoint[]
}

export const RISK_ASSETS = [
  '沪深300',
  '中证500',
  '创业板指',
  '恒生指数',
  '标普500',
  '纳斯达克100',
  'COMEX黄金期货',
  'WTI原油',
  '美元指数DXY',
  '比特币BTC',
]

export const assets = ref<RiskAsset[]>([])
export const loading = ref(true)
export const errorMessage = ref('')

let controller: AbortController | null = null
let loadingPromise: Promise<void> | null = null
let loadToken = 0

/** 严重度序：数值越小越严重。排序语义统一来源。 */
export const LEVEL_SEVERITY: Record<RiskLevel, number> = {
  high: 0,
  elevated: 1,
  watch: 2,
}

export const LEVEL_LABEL: Record<RiskLevel, string> = {
  watch: '值得关注',
  elevated: '中高风险',
  high: '高风险',
}

function percentileOf(value: number, sample: number[]): number | null {
  if (sample.length < 20) {
    return null
  }
  const below = sample.filter((item) => item <= value).length
  return (below / sample.length) * 100
}

function buildAsset(series: MarketSeries): RiskAsset {
  const points = validPoints(series.points)
  const volSeries = rollingVolatility(points, 20)
  const volValues = volSeries.map((item) => item[1])
  const currentVol = volValues.length
    ? volValues[volValues.length - 1]
    : annualizedVolatility(points.slice(-21))
  const sorted = [...volValues].sort((a, b) => a - b)
  const medianVol = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null
  const threshold = sorted.length ? sorted[Math.floor(sorted.length * 0.9)] : null
  const drawdown = maxDrawdown(points.slice(-250))
  return {
    name: series.name,
    category: series.category,
    windCode: series.wind_code ?? null,
    lastDate: series.end_date,
    currentVol,
    percentile: currentVol === null ? null : percentileOf(currentVol, volValues),
    medianVol,
    threshold,
    drawdown: drawdown?.value ?? null,
    volSeries,
  }
}

function levelOfRatio(ratio: number): RiskLevel {
  if (ratio >= 1.35) {
    return 'high'
  }
  if (ratio >= 1.15) {
    return 'elevated'
  }
  return 'watch'
}

/**
 * 将同一资产连续交易日突破同一阈值的异常合并为一个持续事件。
 * 事件只统计最近 260 个交易日结束的异常。
 */
export const events = computed<RiskEvent[]>(() => {
  const list: RiskEvent[] = []
  for (const asset of assets.value) {
    const threshold = asset.threshold
    if (!threshold || threshold <= 0) {
      continue
    }
    const series = asset.volSeries
    const cutoff = series.length - 260

    const flush = (start: number, end: number): void => {
      if (start < 0 || end < 0 || end < cutoff) {
        return
      }
      const points = series.slice(start, end + 1).map(([date, value]) => ({
        date,
        value,
        ratio: value / threshold,
      }))
      const peak = points.reduce(
        (best, point) => (point.ratio > best.ratio ? point : best),
        points[0],
      )
      list.push({
        id: `${asset.name}-${series[start][0]}-${series[end][0]}`,
        asset: asset.name,
        category: asset.category,
        level: levelOfRatio(peak.ratio),
        startDate: series[start][0],
        endDate: series[end][0],
        days: end - start + 1,
        peakDate: peak.date,
        peakValue: peak.value,
        threshold,
        points,
      })
    }

    let runStart = -1
    for (let index = 0; index < series.length; index += 1) {
      const breach = series[index][1] >= threshold
      if (breach && runStart < 0) {
        runStart = index
      }
      if (!breach && runStart >= 0) {
        flush(runStart, index - 1)
        runStart = -1
      }
    }
    if (runStart >= 0) {
      flush(runStart, series.length - 1)
    }
  }
  return list.sort((left, right) => {
    const levelOrder = LEVEL_SEVERITY[left.level] - LEVEL_SEVERITY[right.level]
    if (levelOrder !== 0) {
      return levelOrder
    }
    const ratioDiff = right.peakValue / right.threshold - left.peakValue / left.threshold
    if (Math.abs(ratioDiff) > 1e-9) {
      return ratioDiff
    }
    return left.endDate < right.endDate ? 1 : -1
  })
})

/**
 * 加载全部风险资产行情；单例守卫保证并发或多次调用只产生一次请求。
 * 与悬浮窗共享同一份结果，因此不在组件卸载时取消（避免中断其他订阅者）。
 */
export function loadAll(): Promise<void> {
  if (loadingPromise) {
    return loadingPromise
  }
  const token = ++loadToken
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''

  loadingPromise = (async () => {
    try {
      const seriesList = await Promise.all(
        RISK_ASSETS.map((name) => getMarketSeries(name, signal).catch(() => null)),
      )
      const built = seriesList
        .filter((item): item is MarketSeries => item !== null)
        .map(buildAsset)
        .filter((item) => item.currentVol !== null && item.volSeries.length > 40)

      if (!built.length) {
        throw new Error('历史行情序列不足，暂无法计算滚动波动率')
      }
      assets.value = built
    } catch (error) {
      if (!isAbortError(error)) {
        errorMessage.value = error instanceof Error ? error.message : '风险监测数据加载失败'
      }
    } finally {
      // 仅当仍为当前请求时才清空令牌，避免较早请求的 finally 覆盖较新请求。
      if (loadToken === token) {
        loadingPromise = null
      }
      loading.value = false
    }
  })()
  return loadingPromise
}

export function abortLoading(): void {
  controller?.abort()
}

export function useMarketRiskEvents() {
  return {
    assets,
    loading,
    errorMessage,
    events,
    loadAll,
    abortLoading,
    LEVEL_LABEL,
    LEVEL_SEVERITY,
  }
}
