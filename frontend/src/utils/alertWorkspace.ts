import type { MarketAlertRecord } from '@/composables/useMarketAlertLink'
import type { RiskEvent } from '@/composables/useMarketRiskEvents'
import type { AlertFrame, QuoteFrame } from '@/composables/useMarketSocket'
import type { PipelineAlert, PipelineAlertSummary } from '@/types/pipeline'

/**
 * 预警工作区的纯函数：数据契约转换、跨来源归并去重、区间摘要推导。
 * 规则：
 * 1. 落库预警（alert_events）是权威来源，业务键 = rule|scope|trade_date；
 * 2. WebSocket 价格异动与落库 PRICE_MOVE 同资产同日视为同一事件，保留落库版本；
 * 3. 前端滚动波动率事件若已被落库 VOL_SPIKE 覆盖（同资产、事件区间内任意一天），整体折叠；
 * 4. 排序：风险级别优先，其次触发日期倒序，最后按 id 稳定排序。
 */

export type WorkspaceLevel = 'high' | 'elevated' | 'warning' | 'watch'

export const ALERT_LEVEL_LABEL: Record<WorkspaceLevel, string> = {
  high: '高风险',
  elevated: '中高风险',
  warning: '提示',
  watch: '值得关注',
}

export const ALERT_LEVEL_RANK: Record<WorkspaceLevel, number> = {
  high: 0,
  elevated: 1,
  warning: 2,
  watch: 3,
}

export const RULE_LABELS: Record<string, string> = {
  PRICE_MOVE: '价格异动',
  VOL_SPIKE: '波动率抬升',
  DRAWDOWN: '深度回撤',
  STATE_SHIFT: '状态切换',
}

export const MARKET_SCOPE = 'MARKET'

export function ruleLabel(rule: string): string {
  return RULE_LABELS[rule] ?? rule
}

export function assetLabel(scope: string): string {
  return scope === MARKET_SCOPE ? '市场整体' : scope
}

/** 落库预警的展示模型（面板行）。 */
export interface WorkspaceAlert {
  id: string
  rule: string
  ruleLabel: string
  level: 'high' | 'warning'
  levelLabel: string
  asset: string
  assetLabel: string
  isMarket: boolean
  date: string
  value: number | null
  threshold: number | null
  valueLabel: string | null
  thresholdLabel: string | null
  message: string
  createdAt: string
  taskId: number | null
}

/** 按规则口径格式化触发值：收益率/回撤为百分比，波动率为历史分位。 */
export function formatRuleValue(rule: string, value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) {
    return null
  }
  if (rule === 'PRICE_MOVE') {
    return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(2)}%`
  }
  if (rule === 'DRAWDOWN') {
    return `${(value * 100).toFixed(2)}%`
  }
  if (rule === 'VOL_SPIKE') {
    return `${value.toFixed(0)} 分位`
  }
  return null
}

export function formatRuleThreshold(rule: string, threshold: number | null): string | null {
  if (threshold === null || !Number.isFinite(threshold)) {
    return null
  }
  if (rule === 'PRICE_MOVE' || rule === 'DRAWDOWN') {
    return `${(Math.abs(threshold) * 100).toFixed(0)}%`
  }
  if (rule === 'VOL_SPIKE') {
    return `${threshold.toFixed(0)} 分位`
  }
  return null
}

export function toWorkspaceAlert(alert: PipelineAlert): WorkspaceAlert {
  const isMarket = alert.scope === MARKET_SCOPE
  return {
    id: `db:${alert.id}`,
    rule: alert.rule,
    ruleLabel: ruleLabel(alert.rule),
    level: alert.level === 'high' ? 'high' : 'warning',
    levelLabel: ALERT_LEVEL_LABEL[alert.level === 'high' ? 'high' : 'warning'],
    asset: alert.scope,
    assetLabel: assetLabel(alert.scope),
    isMarket,
    date: alert.trade_date,
    value: alert.value,
    threshold: alert.threshold,
    valueLabel: formatRuleValue(alert.rule, alert.value),
    thresholdLabel: formatRuleThreshold(alert.rule, alert.threshold),
    message: alert.message,
    createdAt: alert.created_at,
    taskId: alert.task_id,
  }
}

/** 落库预警业务键：后端已有唯一约束，这里再按同一键防御性去重。 */
export function pipelineAlertKey(alert: PipelineAlert): string {
  return `${alert.rule}|${alert.scope}|${alert.trade_date}`
}

export function sortWorkspaceAlerts(records: WorkspaceAlert[]): WorkspaceAlert[] {
  return [...records].sort((left, right) => {
    const rank = ALERT_LEVEL_RANK[left.level] - ALERT_LEVEL_RANK[right.level]
    if (rank !== 0) {
      return rank
    }
    if (left.date !== right.date) {
      return left.date < right.date ? 1 : -1
    }
    return left.id < right.id ? -1 : left.id > right.id ? 1 : 0
  })
}

export interface AlertMergeInput {
  /** 落库预警（按当前窗口拉取） */
  pipeline: PipelineAlert[]
  /** WebSocket 价格异动帧 */
  socket: AlertFrame[]
  /** WebSocket 行情快照，用于补足价格异动的触发日期 */
  quotes: Record<string, QuoteFrame>
  /** 前端滚动波动率事件 */
  riskEvents: RiskEvent[]
}

const RULE_TYPE_KEY: Record<string, MarketAlertRecord['typeKey']> = {
  PRICE_MOVE: 'price',
  VOL_SPIKE: 'volatility',
  DRAWDOWN: 'drawdown',
  STATE_SHIFT: 'state',
}

function pipelineRecord(alert: PipelineAlert): MarketAlertRecord {
  const level: MarketAlertRecord['level'] = alert.level === 'high' ? 'high' : 'warning'
  const isMarket = alert.scope === MARKET_SCOPE
  return {
    id: `db:${alert.id}`,
    source: 'backend',
    assetName: alert.scope,
    windCode: null,
    category: null,
    typeKey: RULE_TYPE_KEY[alert.rule] ?? 'price',
    typeLabel: ruleLabel(alert.rule),
    level,
    levelLabel: ALERT_LEVEL_LABEL[level],
    triggerValue: alert.value ?? 0,
    triggerValueLabel: formatRuleValue(alert.rule, alert.value) ?? '--',
    threshold: alert.threshold ?? 0,
    thresholdLabel: formatRuleThreshold(alert.rule, alert.threshold) ?? '--',
    triggerDate: alert.trade_date,
    message: alert.message,
    isMarket,
  }
}

/**
 * 归并「落库预警 + WebSocket 价格异动 + 本地滚动波动率事件」。
 * 落库版本优先：被覆盖的即时/本地记录不会重复出现。
 */
export function mergeAlertSources(input: AlertMergeInput): MarketAlertRecord[] {
  const seen = new Set<string>()
  const records: MarketAlertRecord[] = []
  const pipelineVolSpikes = new Map<string, string[]>()

  for (const alert of input.pipeline) {
    const key = pipelineAlertKey(alert)
    if (seen.has(key)) {
      continue
    }
    seen.add(key)
    if (alert.rule === 'VOL_SPIKE') {
      const dates = pipelineVolSpikes.get(alert.scope) ?? []
      dates.push(alert.trade_date)
      pipelineVolSpikes.set(alert.scope, dates)
    }
    records.push(pipelineRecord(alert))
  }

  const pipelinePriceDates = new Map<string, Set<string>>()
  for (const alert of input.pipeline) {
    if (alert.rule !== 'PRICE_MOVE') {
      continue
    }
    const dates = pipelinePriceDates.get(alert.scope) ?? new Set<string>()
    dates.add(alert.trade_date)
    pipelinePriceDates.set(alert.scope, dates)
  }

  for (const alert of input.socket) {
    const quote = input.quotes[alert.name]
    const triggerDate = quote?.date ?? ''
    if (!triggerDate) {
      continue
    }
    if (pipelinePriceDates.get(alert.name)?.has(triggerDate)) {
      continue
    }
    const key = `socket|${alert.name}|${triggerDate}`
    if (seen.has(key)) {
      continue
    }
    seen.add(key)
    records.push({
      id: `price:${alert.name}:${triggerDate}`,
      source: 'socket',
      assetName: alert.name,
      windCode: null,
      category: quote?.category ?? null,
      typeKey: 'price',
      typeLabel: '价格异动',
      level: 'warning',
      levelLabel: '异动',
      triggerValue: alert.change_pct,
      triggerValueLabel: `${alert.change_pct >= 0 ? '+' : ''}${alert.change_pct.toFixed(2)}%`,
      threshold: alert.threshold,
      thresholdLabel: `${alert.threshold.toFixed(2)}%`,
      triggerDate,
      message: alert.message,
    })
  }

  for (const event of input.riskEvents) {
    const covered = (pipelineVolSpikes.get(event.asset) ?? []).some(
      (date) => date >= event.startDate && date <= event.endDate,
    )
    if (covered) {
      continue
    }
    const key = `risk|${event.asset}|${event.peakDate}`
    if (seen.has(key)) {
      continue
    }
    seen.add(key)
    records.push({
      id: `risk:${event.id}`,
      source: 'risk',
      assetName: event.asset,
      windCode: null,
      category: event.category,
      typeKey: 'volatility',
      typeLabel: '波动率异常',
      level: event.level,
      levelLabel: ALERT_LEVEL_LABEL[event.level],
      triggerValue: event.peakValue,
      triggerValueLabel: `${(event.peakValue * 100).toFixed(1)}%`,
      threshold: event.threshold,
      thresholdLabel: `${(event.threshold * 100).toFixed(1)}%`,
      triggerDate: event.peakDate,
      message: `滚动波动率高于历史 90% 分位${event.days > 1 ? `，连续 ${event.days} 个交易日` : ''}（本地计算，未落库）`,
      startDate: event.startDate,
      endDate: event.endDate,
      days: event.days,
    })
  }

  return records.sort((left, right) => {
    const rank = ALERT_LEVEL_RANK[left.level] - ALERT_LEVEL_RANK[right.level]
    if (rank !== 0) {
      return rank
    }
    if (left.triggerDate !== right.triggerDate) {
      return left.triggerDate < right.triggerDate ? 1 : -1
    }
    return left.id < right.id ? -1 : left.id > right.id ? 1 : 0
  })
}

export interface RangeHighlights {
  /** 区间日均事件数（按有数据的交易日） */
  average: number | null
  topRule: { rule: string; label: string; count: number } | null
  topAsset: { asset: string; count: number } | null
  /** 相对前一等长区间的条数变化；基准不足时为 null */
  previousDelta: number | null
  previousDeltaPct: number | null
}

/** 区间回顾摘要：只使用服务端聚合字段，不生成无来源的结论。 */
export function summarizeRange(
  summary: PipelineAlertSummary | null,
  filteredTotal: number,
): RangeHighlights {
  const empty: RangeHighlights = {
    average: null,
    topRule: null,
    topAsset: null,
    previousDelta: null,
    previousDeltaPct: null,
  }
  if (!summary) {
    return empty
  }
  const rules = Object.entries(summary.by_rule).sort((left, right) => right[1] - left[1])
  const topRule = rules.length
    ? { rule: rules[0][0], label: ruleLabel(rules[0][0]), count: rules[0][1] }
    : null
  const topAsset = summary.top_assets.length
    ? { asset: summary.top_assets[0].asset, count: summary.top_assets[0].count }
    : null
  const previous = summary.previous_total
  const previousDelta = previous === null ? null : filteredTotal - previous
  const previousDeltaPct =
    previous === null || previous <= 0 || previousDelta === null
      ? null
      : (previousDelta / previous) * 100
  return {
    average: summary.days > 0 ? filteredTotal / summary.days : null,
    topRule,
    topAsset,
    previousDelta,
    previousDeltaPct,
  }
}

/** 快捷区间：从有数据的交易日历中取最近 N 个交易日。 */
export function quickTradingRange(
  tradingDates: string[],
  days: number,
): { from: string; to: string } | null {
  const available = tradingDates.slice(0, Math.max(1, days))
  if (!available.length) {
    return null
  }
  return {
    from: available[available.length - 1],
    to: available[0],
  }
}
