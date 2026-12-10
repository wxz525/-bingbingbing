import { onBeforeUnmount, ref } from 'vue'

import { getApiBaseUrl } from '@/api/http'
import type { PipelineAlert, PipelineState } from '@/types/pipeline'

export type SocketStatus = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed'

export interface QuoteFrame {
  name: string
  category: string
  date: string
  value: number
  change: number
  change_pct: number
}

export interface AlertFrame {
  name: string
  level: string
  change_pct: number
  threshold: number
  message: string
}

interface SnapshotFrame {
  type: 'snapshot'
  ts: string
  items: QuoteFrame[]
  alerts: AlertFrame[]
  missing: string[]
}

interface PipelineFrame {
  type: 'pipeline'
  ts: string
  state: PipelineState
  alerts: PipelineAlert[]
}

const TOKEN_KEY = 'fund-archive-token'
const RECONNECT_BASE_MS = 1000
const RECONNECT_MAX_MS = 30000
const HEARTBEAT_MS = 25000
const MAX_ALERTS = 20

function resolveSocketUrl(token: string | null): string {
  const base = getApiBaseUrl()
  let origin: string
  if (base.startsWith('http://') || base.startsWith('https://')) {
    origin = base
  } else {
    const prefix = base.startsWith('/') ? base : `/${base}`
    origin = typeof window === 'undefined' ? '' : `${window.location.origin}${prefix}`
  }
  const wsOrigin = origin.replace(/^http/, 'ws').replace(/\/+$/, '')
  const query = token ? `?token=${encodeURIComponent(token)}` : ''
  return `${wsOrigin}/api/v1/ws/market${query}`
}

/**
 * 行情 WebSocket 客户端：指数退避重连 + 心跳保活 + 订阅管理。
 * 认证开启时从 localStorage 的 fund-archive-token 读取令牌并拼到查询串。
 */
export function useMarketSocket(options: { intervalSeconds?: number; onAlert?: (alert: AlertFrame) => void } = {}) {
  const status = ref<SocketStatus>('idle')
  const attempt = ref(0)
  const lastMessageAt = ref<number | null>(null)
  const quotes = ref<Record<string, QuoteFrame>>({})
  const alerts = ref<AlertFrame[]>([])
  const pipelineState = ref<PipelineState | null>(null)
  const pipelineAlerts = ref<PipelineAlert[]>([])

  let socket: WebSocket | null = null
  let manualClose = false
  let reconnectTimer: number | null = null
  let heartbeatTimer: number | null = null
  let subscribed: string[] = []
  let intervalSeconds = options.intervalSeconds ?? 5

  function clearTimers(): void {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    if (heartbeatTimer !== null) {
      window.clearInterval(heartbeatTimer)
      heartbeatTimer = null
    }
  }

  function send(payload: Record<string, unknown>): boolean {
    if (!socket || socket.readyState !== WebSocket.OPEN) return false
    socket.send(JSON.stringify(payload))
    return true
  }

  function scheduleReconnect(): void {
    if (manualClose) return
    clearTimers()
    const delay = Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** attempt.value)
    const jitter = Math.floor(Math.random() * 400)
    attempt.value += 1
    status.value = 'reconnecting'
    reconnectTimer = window.setTimeout(connect, delay + jitter)
  }

  function handleSnapshot(frame: SnapshotFrame): void {
    const merged = { ...quotes.value }
    for (const item of frame.items) {
      merged[item.name] = item
    }
    quotes.value = merged
    if (frame.alerts.length > 0) {
      alerts.value = [...frame.alerts, ...alerts.value].slice(0, MAX_ALERTS)
      frame.alerts.forEach((alert) => options.onAlert?.(alert))
    }
  }

  function handleMessage(event: MessageEvent<string>): void {
    lastMessageAt.value = Date.now()
    let frame: Record<string, unknown>
    try {
      frame = JSON.parse(event.data) as Record<string, unknown>
    } catch {
      return
    }
    switch (frame.type) {
      case 'hello':
        status.value = 'open'
        attempt.value = 0
        if (subscribed.length > 0) {
          send({ action: 'subscribe', assets: subscribed, interval: intervalSeconds })
        }
        break
      case 'subscribed':
        if (typeof frame.interval === 'number') intervalSeconds = frame.interval
        break
      case 'snapshot':
        handleSnapshot(frame as unknown as SnapshotFrame)
        break
      case 'pipeline': {
        const pipeline = frame as unknown as PipelineFrame
        if (pipeline.state) pipelineState.value = pipeline.state
        if (Array.isArray(pipeline.alerts)) pipelineAlerts.value = pipeline.alerts
        break
      }
      case 'error':
        console.warn('[market-ws]', frame.code, frame.message)
        break
      default:
        break
    }
  }

  function connect(): void {
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      return
    }
    manualClose = false
    status.value = attempt.value > 0 ? 'reconnecting' : 'connecting'
    const token = typeof window === 'undefined' ? null : window.localStorage.getItem(TOKEN_KEY)
    try {
      socket = new WebSocket(resolveSocketUrl(token))
    } catch {
      scheduleReconnect()
      return
    }
    socket.onopen = () => {
      status.value = 'open'
      attempt.value = 0
      heartbeatTimer = window.setInterval(() => send({ action: 'ping' }), HEARTBEAT_MS)
    }
    socket.onmessage = handleMessage
    socket.onerror = () => {
      socket?.close()
    }
    socket.onclose = () => {
      clearTimers()
      socket = null
      if (manualClose) {
        status.value = 'closed'
        return
      }
      scheduleReconnect()
    }
  }

  function subscribe(names: string[], interval?: number): void {
    subscribed = [...names]
    if (typeof interval === 'number') intervalSeconds = interval
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      connect()
      return
    }
    send({ action: 'subscribe', assets: subscribed, interval: intervalSeconds })
  }

  function disconnect(): void {
    manualClose = true
    clearTimers()
    socket?.close()
    socket = null
    status.value = 'closed'
  }

  onBeforeUnmount(disconnect)

  return {
    status,
    attempt,
    lastMessageAt,
    quotes,
    alerts,
    pipelineState,
    pipelineAlerts,
    connect,
    subscribe,
    disconnect,
  }
}
