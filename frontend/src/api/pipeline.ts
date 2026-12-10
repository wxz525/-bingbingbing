import { ApiRequestError, getApiBaseUrl } from '@/api/http'
import { isAbortError } from '@/utils/format'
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

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      headers: { Accept: 'application/json', ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
      ...init,
    })
  } catch (error) {
    if (isAbortError(error)) {
      throw error
    }
    throw new ApiRequestError(0, 'NETWORK_ERROR', '网络异常，请检查后端服务是否可用')
  }

  const raw = await response.text()
  let payload: unknown = null
  if (raw) {
    try {
      payload = JSON.parse(raw) as unknown
    } catch {
      payload = null
    }
  }
  if (!response.ok) {
    const body = (payload ?? {}) as { code?: string; message?: string; field_errors?: Record<string, string> }
    throw new ApiRequestError(
      response.status,
      body.code ?? `HTTP_${response.status}`,
      body.message ?? '市场状态接口调用失败',
      body.field_errors ?? {},
    )
  }
  return payload as T
}

/** 最新市场状态；尚未回放时后端返回 404 PIPELINE_STATE_NOT_FOUND。 */
export function fetchLatestState(signal?: AbortSignal): Promise<PipelineState> {
  return requestJson<PipelineState>(PIPELINE_PATHS.latestState, { method: 'GET', signal })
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
  return requestJson<PipelineAlertListResponse>(path, { method: 'GET', signal })
}
