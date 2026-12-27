import { fetchJson } from '@/api/http'
import type { PipelineAlertListResponse, PipelineState } from '@/types/pipeline'

export const PIPELINE_PATHS = {
  latestState: '/api/v1/pipeline/state/latest',
  alerts: '/api/v1/pipeline/alerts',
}

export interface AlertQuery {
  limit?: number
  offset?: number
  tradeDate?: string
  startDate?: string
  endDate?: string
  level?: 'warning' | 'high'
  asset?: string
  rule?: 'PRICE_MOVE' | 'VOL_SPIKE' | 'DRAWDOWN' | 'STATE_SHIFT'
  order?: 'date' | 'risk'
}

function requestJson<T>(path: string, init: { signal?: AbortSignal } = {}): Promise<T> {
  return fetchJson<T>(path, {
    method: 'GET',
    signal: init.signal,
    fallbackMessage: '市场状态接口调用失败',
  })
}

/** 最新市场状态；尚未回放时后端返回 404 PIPELINE_STATE_NOT_FOUND。 */
export function fetchLatestState(signal?: AbortSignal): Promise<PipelineState> {
  return requestJson<PipelineState>(PIPELINE_PATHS.latestState, { signal })
}

/**
 * 预警事件：日期区间/级别/资产/规则过滤 + 服务端聚合。
 * 只传当前筛选范围，避免把全量历史事件拉到浏览器再筛选。
 */
export function fetchAlerts(query: AlertQuery = {}, signal?: AbortSignal): Promise<PipelineAlertListResponse> {
  const params = new URLSearchParams()
  if (query.limit !== undefined) params.set('limit', String(query.limit))
  if (query.offset !== undefined) params.set('offset', String(query.offset))
  if (query.tradeDate) params.set('trade_date', query.tradeDate)
  if (query.startDate) params.set('start_date', query.startDate)
  if (query.endDate) params.set('end_date', query.endDate)
  if (query.level) params.set('level', query.level)
  if (query.asset) params.set('asset', query.asset)
  if (query.rule) params.set('rule', query.rule)
  if (query.order) params.set('order', query.order)
  const search = params.toString()
  const path = search ? `${PIPELINE_PATHS.alerts}?${search}` : PIPELINE_PATHS.alerts
  return requestJson<PipelineAlertListResponse>(path, { signal })
}
