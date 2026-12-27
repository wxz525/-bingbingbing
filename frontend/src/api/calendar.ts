import type { CalendarEventsResponse } from '@/types/calendar'
import { fetchJson } from '@/api/http'

export const CALENDAR_PATHS = {
  events: '/api/v1/economic-calendar/events',
}

function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return fetchJson<T>(path, { signal, fallbackMessage: '经济日历数据加载失败' })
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
