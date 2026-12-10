import { computed, nextTick, ref, watch } from 'vue'

import { ApiRequestError } from '@/api/http'
import { fetchAlerts, type AlertQuery } from '@/api/pipeline'
import type {
  PipelineAlert,
  PipelineAlertRange,
  PipelineAlertSummary,
} from '@/types/pipeline'
import {
  quickTradingRange,
  sortWorkspaceAlerts,
  summarizeRange,
  toWorkspaceAlert,
  type WorkspaceAlert,
} from '@/utils/alertWorkspace'
import { isAbortError } from '@/utils/format'
import { readUrlQuery, writeUrlQuery } from '@/utils/urlState'

/**
 * 预警工作区的共享状态（模块级单例）：
 * 概况条与明细面板复用同一份筛选/数据/请求，避免重复查询与数字不一致。
 * 筛选条件写入 URL query（alertMode/from/to/level/scope），刷新可恢复。
 */

type Mode = 'day' | 'range'

const PAGE = 100
const QUICK_DAYS = [7, 30, 100]
const URL_KEYS = ['alertMode', 'from', 'to', 'level', 'scope'] as const

const mode = ref<Mode>('day')
const day = ref('')
const rangeStart = ref('')
const rangeEnd = ref('')
const level = ref<'' | 'warning' | 'high'>('')
const asset = ref('')

const range = ref<PipelineAlertRange | null>(null)
const items = ref<PipelineAlert[]>([])
const summary = ref<PipelineAlertSummary | null>(null)
const filteredTotal = ref(0)
const total = ref(0)
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')

let initialized = false
let started = false
let applyingHistory = false
let controller: AbortController | null = null
let requestSeq = 0

const records = computed<WorkspaceAlert[]>(() =>
  sortWorkspaceAlerts(items.value.map(toWorkspaceAlert)),
)

const highlights = computed(() => summarizeRange(summary.value, filteredTotal.value))

const levelChips = computed(() => {
  const value = summary.value
  if (!value) {
    return []
  }
  return [
    { key: 'high', label: '高风险', count: value.high },
    { key: 'warning', label: '提示', count: value.warning },
  ]
})

const boundText = computed(() => {
  const value = range.value
  if (!value?.min_date || !value?.max_date) {
    return '库内暂无可用日期'
  }
  return `可选范围 ${value.min_date} ~ ${value.max_date}`
})

const scopeText = computed(() => {
  if (mode.value === 'day') {
    return day.value ? `单日 ${day.value}` : '单日'
  }
  if (rangeStart.value && rangeEnd.value) {
    return `${rangeStart.value} ~ ${rangeEnd.value}`
  }
  return '区间回顾'
})

const dataDateText = computed(() => range.value?.latest_date ?? '--')

const rangeValue = computed<string[] | null>({
  get: () => (rangeStart.value && rangeEnd.value ? [rangeStart.value, rangeEnd.value] : null),
  set: (value) => {
    if (value && value.length === 2) {
      rangeStart.value = value[0]
      rangeEnd.value = value[1]
    }
  },
})

function toDateString(date: Date): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const dayOfMonth = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${dayOfMonth}`
}

/** 日期选择器只能选库内真实存在的最早~最晚日期。 */
function disabledDate(date: Date): boolean {
  const value = range.value
  if (!value?.min_date || !value?.max_date) {
    return false
  }
  const text = toDateString(date)
  return text < value.min_date || text > value.max_date
}

function baseQuery(offset = 0): AlertQuery {
  const query: AlertQuery = { limit: PAGE, offset, order: 'risk' }
  if (mode.value === 'day') {
    if (day.value) {
      query.startDate = day.value
      query.endDate = day.value
    }
  } else {
    if (rangeStart.value) query.startDate = rangeStart.value
    if (rangeEnd.value) query.endDate = rangeEnd.value
  }
  if (level.value) query.level = level.value
  if (asset.value) query.asset = asset.value
  return query
}

function applyResponse(response: Awaited<ReturnType<typeof fetchAlerts>>, append: boolean): void {
  items.value = append ? [...items.value, ...response.items] : response.items
  range.value = response.range
  summary.value = response.summary
  filteredTotal.value = response.filtered_total
  total.value = response.total
}

async function load(): Promise<void> {
  const seq = ++requestSeq
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const response = await fetchAlerts(baseQuery(0), controller.signal)
    if (seq !== requestSeq) {
      return
    }
    applyResponse(response, false)
  } catch (err) {
    if (isAbortError(err) || seq !== requestSeq) {
      return
    }
    error.value = err instanceof ApiRequestError ? err.message : '预警数据加载失败'
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

async function loadMore(): Promise<void> {
  if (loading.value || loadingMore.value || items.value.length >= filteredTotal.value) {
    return
  }
  const seq = requestSeq
  loadingMore.value = true
  try {
    const response = await fetchAlerts(baseQuery(items.value.length))
    if (seq !== requestSeq) {
      return
    }
    applyResponse(response, true)
  } catch (err) {
    if (!isAbortError(err)) {
      error.value = err instanceof ApiRequestError ? err.message : '加载更多失败'
    }
  } finally {
    loadingMore.value = false
  }
}

function applyQuick(days: number): void {
  const quick = quickTradingRange(range.value?.trading_dates ?? [], days)
  if (!quick) {
    return
  }
  mode.value = 'range'
  rangeStart.value = quick.from
  rangeEnd.value = quick.to
}

function onModeChange(value: string | number | boolean): void {
  const next: Mode = value === 'range' ? 'range' : 'day'
  if (next === mode.value) {
    return
  }
  mode.value = next
  if (next === 'range' && (!rangeStart.value || !rangeEnd.value)) {
    applyQuick(30)
  }
  if (next === 'day' && !day.value) {
    day.value = range.value?.latest_date ?? ''
  }
}

function resetFilters(): void {
  level.value = ''
  asset.value = ''
}

function restoreFromUrl(): boolean {
  const params = readUrlQuery()
  const hasFilter = URL_KEYS.some((key) => params.has(key))
  mode.value = params.get('alertMode') === 'range' ? 'range' : 'day'
  const from = params.get('from') ?? ''
  const to = params.get('to') ?? ''
  if (mode.value === 'day') {
    day.value = from || ''
  } else {
    rangeStart.value = from
    rangeEnd.value = to
  }
  const levelParam = params.get('level')
  level.value = levelParam === 'high' || levelParam === 'warning' ? levelParam : ''
  asset.value = params.get('scope') ?? ''
  return hasFilter
}

function syncUrl(historyMode: 'push' | 'replace' = 'push'): void {
  if (!started) {
    return
  }
  const from = mode.value === 'day' ? day.value : rangeStart.value
  const to = mode.value === 'day' ? day.value : rangeEnd.value
  writeUrlQuery(
    {
      alertMode: mode.value,
      from: from || null,
      to: to || null,
      level: level.value || null,
      scope: asset.value || null,
    },
    historyMode,
  )
}

function onPopState(): void {
  applyingHistory = true
  restoreFromUrl()
  void load()
  void nextTick(() => {
    applyingHistory = false
  })
}

function init(): void {
  if (initialized) {
    return
  }
  initialized = true
  window.addEventListener('popstate', onPopState)
  restoreFromUrl()

  void (async () => {
    const needsDefault = mode.value === 'day' ? !day.value : !rangeStart.value || !rangeEnd.value
    try {
      if (needsDefault) {
        // 先取范围元数据（limit=1），拿到最新有效交易日与交易日历后确定默认筛选。
        const meta = await fetchAlerts({ limit: 1 })
        range.value = meta.range
        if (mode.value === 'day') {
          day.value = meta.range.latest_date ?? ''
        } else {
          applyQuick(30)
        }
      }
    } catch (err) {
      error.value = err instanceof ApiRequestError ? err.message : '预警范围加载失败'
    }
    await load()
    started = true
    // 初始化只替换当前历史记录，避免刷新后多出一条“空筛选”历史。
    syncUrl('replace')
  })()
}

watch([mode, day, rangeStart, rangeEnd, level, asset], () => {
  if (!started || applyingHistory) {
    return
  }
  syncUrl('push')
  void load()
})

export function useAlertWorkspace() {
  init()
  return {
    QUICK_DAYS,
    mode,
    day,
    rangeStart,
    rangeEnd,
    rangeValue,
    level,
    asset,
    range,
    items,
    summary,
    filteredTotal,
    total,
    loading,
    loadingMore,
    error,
    records,
    highlights,
    levelChips,
    boundText,
    scopeText,
    dataDateText,
    disabledDate,
    load,
    loadMore,
    applyQuick,
    onModeChange,
    resetFilters,
  }
}
