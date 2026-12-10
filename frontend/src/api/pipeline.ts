import { ApiRequestError, getApiBaseUrl } from '@/api/http'
import { isAbortError } from '@/utils/format'
import type {
  PipelineAlert,
  PipelineAlertListResponse,
  PipelineDemoPurgeResponse,
  PipelineDemoSeedResponse,
  PipelineState,
  PipelineTask,
  PipelineTaskListResponse,
} from '@/types/pipeline'

export const PIPELINE_PATHS = {
  tasks: '/api/v1/pipeline/tasks',
  task: (id: number) => `/api/v1/pipeline/tasks/${id}`,
  latestState: '/api/v1/pipeline/state/latest',
  states: (limit: number) => `/api/v1/pipeline/states?limit=${limit}`,
  alerts: (limit: number) => `/api/v1/pipeline/alerts?limit=${limit}`,
  demoSeed: (days: number) => `/api/v1/pipeline/demo/seed?days=${days}`,
  demo: '/api/v1/pipeline/demo',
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

export function fetchStates(limit = 20, signal?: AbortSignal): Promise<{ items: PipelineState[] }> {
  return requestJson<{ items: PipelineState[] }>(PIPELINE_PATHS.states(limit), { method: 'GET', signal })
}

export function submitReplay(
  bars = 120,
  assets?: string[],
  coreAssets?: string[],
): Promise<PipelineTask> {
  const body: Record<string, unknown> = { task_type: 'replay', bars }
  if (assets && assets.length) body.assets = assets
  if (coreAssets && coreAssets.length) body.core_assets = coreAssets
  return requestJson<PipelineTask>(PIPELINE_PATHS.tasks, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function fetchTask(id: number, signal?: AbortSignal): Promise<PipelineTask> {
  return requestJson<PipelineTask>(PIPELINE_PATHS.task(id), { method: 'GET', signal })
}

export function fetchTasks(limit = 5, signal?: AbortSignal): Promise<PipelineTaskListResponse> {
  return requestJson<PipelineTaskListResponse>(`${PIPELINE_PATHS.tasks}?limit=${limit}`, {
    method: 'GET',
    signal,
  })
}

export function seedDemoData(days = 400): Promise<PipelineDemoSeedResponse> {
  return requestJson<PipelineDemoSeedResponse>(PIPELINE_PATHS.demoSeed(days), { method: 'POST' })
}

export function purgeDemoData(): Promise<PipelineDemoPurgeResponse> {
  return requestJson<PipelineDemoPurgeResponse>(PIPELINE_PATHS.demo, { method: 'DELETE' })
}

/** 轮询任务直到完成，返回最终任务；超时抛错。 */
export async function waitForTask(
  id: number,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<PipelineTask> {
  const interval = options.intervalMs ?? 400
  const deadline = Date.now() + (options.timeoutMs ?? 30000)
  let task = await fetchTask(id)
  while (task.status === 'pending' || task.status === 'running') {
    if (Date.now() > deadline) {
      throw new ApiRequestError(0, 'TASK_TIMEOUT', '任务处理超时，请稍后在预警列表中查看结果')
    }
    await new Promise((resolve) => window.setTimeout(resolve, interval))
    task = await fetchTask(id)
  }
  if (task.status === 'failed') {
    throw new ApiRequestError(0, 'TASK_FAILED', task.error ?? '任务处理失败')
  }
  return task
}

export type { PipelineAlert }
