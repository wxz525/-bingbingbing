import { ApiRequestError, getApiBaseUrl } from '@/api/http'
import { isAbortError } from '@/utils/format'
import type { PipelineAlertListResponse, PipelineState } from '@/types/pipeline'

export const PIPELINE_PATHS = {
  latestState: '/api/v1/pipeline/state/latest',
  alerts: (limit: number) => `/api/v1/pipeline/alerts?limit=${limit}`,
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

export function fetchAlerts(limit = 8, signal?: AbortSignal): Promise<PipelineAlertListResponse> {
  return requestJson<PipelineAlertListResponse>(PIPELINE_PATHS.alerts(limit), { method: 'GET', signal })
}
