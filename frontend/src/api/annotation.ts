import type {
  AnnotationDetailResponse,
  AnnotationEventListResponse,
  AnnotationItem,
  AnnotationLabel,
  AnnotationModelRun,
  AnnotationSpec,
  AnnotationStatsResponse,
} from '@/types/annotation'
import { ApiRequestError, getApiBaseUrl } from '@/api/http'
import { isAbortError } from '@/utils/format'

const BASE = '/api/v1/macro-annotation'

function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = localStorage.getItem('token')
  if (token) headers.Authorization = `Bearer ${token}`
  return headers
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  signal?: AbortSignal,
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      ...options,
      headers: { ...authHeaders(), ...(options.headers || {}) },
      signal,
    })
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new ApiRequestError(0, 'NETWORK_ERROR', '网络异常，请检查后端服务是否可用')
  }
  const raw = await response.text()
  let payload: unknown = null
  if (raw) {
    try { payload = JSON.parse(raw) } catch { payload = null }
  }
  if (!response.ok) {
    const body = (payload ?? {}) as { code?: string; message?: string }
    throw new ApiRequestError(
      response.status,
      body.code ?? `HTTP_${response.status}`,
      body.message ?? '请求失败',
    )
  }
  return payload as T
}

export function getSpec(signal?: AbortSignal) {
  return request<AnnotationSpec>(`${BASE}/spec`, { method: 'GET' }, signal)
}

export function listEvents(
  params: {
    start?: string
    end?: string
    event_type?: string
    status?: string
    keyword?: string
    importance?: string
    assignee?: string
    has_label?: boolean
    country?: number
    source_type?: 'calendar' | 'news' | 'summary'
    curated?: boolean
    limit?: number
    offset?: number
  } = {},
  signal?: AbortSignal,
) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') search.set(k, String(v))
  })
  const q = search.toString()
  return request<AnnotationEventListResponse>(`${BASE}/events${q ? `?${q}` : ''}`, { method: 'GET' }, signal)
}

export function getEventDetail(eventId: string, signal?: AbortSignal) {
  return request<AnnotationDetailResponse>(`${BASE}/events/${encodeURIComponent(eventId)}`, { method: 'GET' }, signal)
}

/** 重新生成类型均衡的精选资讯集（10 类 × 10 条，admin 权限） */
export function refreshNewsSample() {
  return request<{ total: number; distribution: Record<string, number> }>(
    `${BASE}/news-sample/refresh`,
    { method: 'POST' },
  )
}

export function suggest(eventId: string) {
  return request<AnnotationLabel>(`${BASE}/events/${encodeURIComponent(eventId)}/suggest`, { method: 'POST' })
}

export interface SaveParams {
  label: AnnotationLabel
  action: string
  expected_version?: number | null
  note?: string | null
}

export function saveAnnotation(eventId: string, params: SaveParams) {
  return request<AnnotationItem>(`${BASE}/events/${encodeURIComponent(eventId)}/annotation`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  })
}

export function reviewAnnotation(eventId: string, params: SaveParams) {
  return request<AnnotationItem>(`${BASE}/events/${encodeURIComponent(eventId)}/review`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  })
}

export function getStats(signal?: AbortSignal) {
  return request<AnnotationStatsResponse>(`${BASE}/stats`, { method: 'GET' }, signal)
}

export function trainModel() {
  return request<AnnotationModelRun>(`${BASE}/models/train`, { method: 'POST' })
}

export function listModelRuns(signal?: AbortSignal) {
  return request<AnnotationModelRun[]>(`${BASE}/models/runs`, { method: 'GET' }, signal)
}

export function activateModel(modelVersion: string) {
  return request<{ model_version: string; is_active: boolean; activated_by: string }>(
    `${BASE}/models/${encodeURIComponent(modelVersion)}/activate`,
    { method: 'POST' },
  )
}

export function getActiveModel(signal?: AbortSignal) {
  return request<AnnotationModelRun | null>(`${BASE}/models/active`, { method: 'GET' }, signal)
}

// ---------- 资金流原文 ----------
export interface CapitalFlowListItem {
  name: string; date: string; institution: string; title: string;
  topics: string[]; sentiment: string | null; preview: string;
}

export function nearbyCapitalFlow(date: string, days = 14, limit = 5) {
  return request<CapitalFlowListItem[]>(
    `${BASE}/capital-flow/nearby?date=${encodeURIComponent(date)}&days=${days}&limit=${limit}`,
    { method: 'GET' },
  )
}

export function getCapitalFlow(name: string) {
  return request<CapitalFlowListItem & { content: string }>(
    `${BASE}/capital-flow/${encodeURIComponent(name)}`,
    { method: 'GET' },
  )
}
