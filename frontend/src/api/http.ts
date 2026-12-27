const DEFAULT_BASE_URL = 'http://127.0.0.1:8000'

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL
  const base = configured && configured.trim() ? configured.trim() : DEFAULT_BASE_URL
  return base.replace(/\/+$/, '')
}

export class ApiRequestError extends Error {
  readonly status: number
  readonly code: string
  readonly fieldErrors: Record<string, string>

  constructor(
    status: number,
    code: string,
    message: string,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.code = code
    this.fieldErrors = fieldErrors
  }
}

/**
 * 首屏会同时请求几十条行情序列，一次性打满连接会让后端限流（429）与请求排队。
 * 这里统一限制并发数并做失败重试，保证任何页面打开都能加载完成。
 */
const MAX_CONCURRENT_REQUESTS = 8
const MAX_ATTEMPTS = 3
const MAX_RETRY_DELAY_MS = 2000
const RETRYABLE_STATUS = new Set([408, 429, 500, 502, 503, 504])

interface WaitingSlot {
  grant: () => void
  abort: (error: Error) => void
}

let activeRequests = 0
const waitingSlots: WaitingSlot[] = []

function abortError(signal?: AbortSignal): Error {
  const reason = signal?.reason
  if (reason instanceof Error) {
    return reason
  }
  const error = new Error('请求已取消')
  error.name = 'AbortError'
  return error
}

function acquireSlot(signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) {
    return Promise.reject(abortError(signal))
  }
  if (activeRequests < MAX_CONCURRENT_REQUESTS) {
    activeRequests += 1
    return Promise.resolve()
  }
  return new Promise<void>((resolve, reject) => {
    const slot: WaitingSlot = {
      grant: () => {
        signal?.removeEventListener('abort', onAbort)
        activeRequests += 1
        resolve()
      },
      abort: (error) => {
        signal?.removeEventListener('abort', onAbort)
        reject(error)
      },
    }
    function onAbort(): void {
      const index = waitingSlots.indexOf(slot)
      if (index >= 0) {
        waitingSlots.splice(index, 1)
      }
      slot.abort(abortError(signal))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
    waitingSlots.push(slot)
  })
}

function releaseSlot(): void {
  activeRequests = Math.max(0, activeRequests - 1)
  const next = waitingSlots.shift()
  next?.grant()
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError(signal))
      return
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    function onAbort(): void {
      clearTimeout(timer)
      reject(abortError(signal))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function retryDelay(attempt: number, response: Response): number {
  const header = response.headers.get('Retry-After') ?? response.headers.get('retry-after') ?? ''
  const seconds = Number(header.trim())
  if (header.trim() && Number.isFinite(seconds) && seconds >= 0) {
    return Math.min(MAX_RETRY_DELAY_MS, Math.max(120, seconds * 1000))
  }
  return Math.min(MAX_RETRY_DELAY_MS, 200 * 2 ** attempt)
}

export interface JsonRequestOptions {
  method?: string
  body?: unknown
  signal?: AbortSignal
  /** 非 2xx 且后端没有返回 message 时展示的兜底文案 */
  fallbackMessage?: string
}

type AttemptResult<T> =
  | { ok: true; payload: T }
  | { ok: false; error: ApiRequestError; retryable: boolean; delayMs: number }

async function attemptJson<T>(
  url: string,
  options: JsonRequestOptions,
  attempt: number,
): Promise<AttemptResult<T>> {
  const { method = 'GET', body, signal, fallbackMessage = '数据加载失败' } = options
  await acquireSlot(signal)
  try {
    let response: Response
    try {
      response = await fetch(url, {
        method,
        headers:
          body === undefined
            ? { Accept: 'application/json' }
            : { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
      })
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') {
        throw error
      }
      if (signal?.aborted) {
        throw abortError(signal)
      }
      return {
        ok: false,
        error: new ApiRequestError(0, 'NETWORK_ERROR', '网络异常，请检查后端服务是否可用'),
        retryable: true,
        delayMs: Math.min(MAX_RETRY_DELAY_MS, 300 * 2 ** attempt),
      }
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
      const errorBody = (payload ?? {}) as {
        code?: string
        message?: string
        field_errors?: Record<string, string>
      }
      return {
        ok: false,
        error: new ApiRequestError(
          response.status,
          errorBody.code ?? `HTTP_${response.status}`,
          errorBody.message ?? fallbackMessage,
          errorBody.field_errors ?? {},
        ),
        retryable: RETRYABLE_STATUS.has(response.status),
        delayMs: retryDelay(attempt, response),
      }
    }

    return { ok: true, payload: payload as T }
  } finally {
    releaseSlot()
  }
}

/** 统一的 JSON 请求入口：限并发 + 429/5xx/网络抖动自动重试。 */
export async function fetchJson<T>(path: string, options: JsonRequestOptions = {}): Promise<T> {
  const url = `${getApiBaseUrl()}${path}`
  for (let attempt = 0; ; attempt += 1) {
    const result = await attemptJson<T>(url, options, attempt)
    if (result.ok) {
      return result.payload
    }
    if (!result.retryable || attempt + 1 >= MAX_ATTEMPTS) {
      throw result.error
    }
    await sleep(result.delayMs, options.signal)
  }
}
