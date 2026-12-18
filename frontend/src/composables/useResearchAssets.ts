import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { getMarketSeries, listMarketAssets } from '@/api/market'
import type { MarketAsset } from '@/types/market'
import { validPoints, type Point } from '@/utils/marketOverview'

export type ResearchTab = 'correlation' | 'compare' | 'ratios' | 'scenario'
type Mode = Exclude<ResearchTab, 'ratios'>

export function useResearchAssets(tab: Ref<ResearchTab>, visible: () => boolean) {
  const mode = computed<Mode>(() => tab.value === 'ratios' ? 'correlation' : tab.value)
  const catalog = shallowRef<MarketAsset[]>([])
  const choices = ref<Partial<Record<Mode, string[]>>>({})
  const selected = computed(() => choices.value[mode.value] ?? [])
  const search = ref('')
  const onlySelected = ref(false)
  const limit = computed(() => mode.value === 'compare' ? 5 : Infinity)
  const loading = ref(false)
  const error = ref('')
  const busy = ref(false)
  const seriesError = ref('')
  const series = shallowRef<Record<string, Point[]>>({})
  const revision = ref(0)
  let request: AbortController | undefined
  const eligible = (key: Mode, a: MarketAsset) => a.row_count > 1 && (key === 'correlation' || a.field !== 'yield')
  const yields = computed(() => catalog.value.filter(a => a.field === 'yield' && selected.value.includes(a.name)).map(a => a.name))
  const groups = computed(() => {
    const term = search.value.trim().toLowerCase()
    const result = new Map<string, MarketAsset[]>()
    for (const asset of catalog.value) {
      if (!eligible(mode.value, asset) || (onlySelected.value && !selected.value.includes(asset.name))) continue
      if (![asset.name, asset.category, asset.wind_code].some(value => value?.toLowerCase().includes(term))) continue
      if (!result.has(asset.category)) result.set(asset.category, [])
      result.get(asset.category)!.push(asset)
    }
    return Array.from(result, ([category, items]) => ({ category, items }))
  })

  function toggle(name: string) {
    const current = selected.value
    if (current.includes(name)) choices.value[mode.value] = current.filter(item => item !== name)
    else if (current.length < limit.value) choices.value[mode.value] = [...current, name]
  }

  async function refresh(force = true) {
    if (!visible() || request) return
    const controller = new AbortController()
    request = controller
    loading.value = true
    error.value = ''
    try {
      const { items } = await listMarketAssets(controller.signal)
      if (controller.signal.aborted) return
      const changed = JSON.stringify(items) !== JSON.stringify(catalog.value)
      if (!changed && !force && catalog.value.length) return
      catalog.value = items
      for (const key of ['correlation', 'compare', 'scenario'] as const) {
        const available = items.filter(a => eligible(key, a))
        const existing = choices.value[key]
        if (existing) {
          choices.value[key] = existing.filter(name => available.some(a => a.name === name))
        } else {
          // Prefer one price series from each category before filling the remaining slots.
          const prices = available.filter(a => a.field !== 'yield')
          const first = prices.filter((a, i) => prices.findIndex(b => b.category === a.category) === i)
          choices.value[key] = [...new Set([...first, ...available].map(a => a.name))].slice(0, key === 'compare' ? 4 : 7)
        }
      }
      revision.value++
    } catch (e) {
      if (!controller.signal.aborted) error.value = e instanceof Error ? e.message : '资产目录加载失败'
    } finally {
      loading.value = false
      request = undefined
    }
  }

  const cache = new Map<string, Point[]>()
  watch(revision, () => cache.clear())
  watch([selected, tab, revision], async ([names, current], _, cleanup) => {
    seriesError.value = ''
    busy.value = false
    if (current === 'compare' || current === 'ratios' || names.length < 2) return
    const controller = new AbortController()
    const signal = controller.signal
    busy.value = true
    const timer = setTimeout(async () => {
      try {
        const missing = names.filter(name => !cache.has(name))
        for (let i = 0; i < missing.length; i += 4) {
          await Promise.all(missing.slice(i, i + 4).map(async name => {
            const response = await getMarketSeries(name, signal)
            if (signal.aborted) return
            const points = validPoints(response.points)
            if (points.length < 2) throw new Error(name + ' 的历史行情不足，请调整选择')
            cache.set(name, points)
          }))
          if (signal.aborted) return
        }
        series.value = Object.fromEntries(names.map(name => [name, cache.get(name)!]))
      } catch (e) {
        if (!signal.aborted) seriesError.value = e instanceof Error ? e.message : '历史行情加载失败'
      } finally {
        if (!signal.aborted) busy.value = false
      }
    }, 180)
    cleanup(() => { clearTimeout(timer); controller.abort() })
  })

  watch(tab, () => { search.value = ''; onlySelected.value = false })
  watch(visible, active => { if (active) void refresh(false) })
  const sync = () => { if (document.visibilityState !== 'hidden') void refresh(false) }
  let interval: ReturnType<typeof setInterval>
  onMounted(() => {
    sync()
    interval = setInterval(sync, 60000)
    window.addEventListener('focus', sync)
  })
  onBeforeUnmount(() => {
    request?.abort()
    clearInterval(interval)
    window.removeEventListener('focus', sync)
  })
  return { catalog, selected, search, onlySelected, groups, limit, toggle, refresh, loading, error,
    series, seriesError, busy, yields }
}
