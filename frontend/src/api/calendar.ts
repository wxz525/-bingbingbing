import type { CalendarEventsResponse } from '@/types/calendar'
import { ApiRequestError, getApiBaseUrl } from '@/api/http'
import { isAbortError } from '@/utils/format'

export const CALENDAR_PATHS = {
  events: '/api/v1/economic-calendar/events',
}

async function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal,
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
    const body = (payload ?? {}) as { code?: string; message?: string }
    throw new ApiRequestError(
      response.status,
      body.code ?? `HTTP_${response.status}`,
      body.message ?? '经济日历数据加载失败',
    )
  }

  return payload as T
}

export function getCalendarEvents(
  params: { start?: string; end?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<CalendarEventsResponse> {
  const search = new URLSearchParams()
  if (params.start) {
    search.set('start', params.start)
  }
  if (params.end) {
    search.set('end', params.end)
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit))
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset))
  }
  const query = search.toString()
  return requestJson<CalendarEventsResponse>(
    `${CALENDAR_PATHS.events}${query ? `?${query}` : ''}`,
    signal,
  )
}
