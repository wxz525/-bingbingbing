<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { fetchJson } from '@/api/http'
import { numberText, summarize, type Point } from '@/utils/macro'
import MacroCurve from './MacroCurve.vue'
interface Meta {
  indicator_id: number
  sheet_code: string
  display_name: string
  unit: string | null
  frequency: string | null
  indicator_name: string | null
  source_name: string | null
}
interface Result<T> {
  items: T[]
  total: number
}
const catalog = ref<Meta[]>([]),
  search = ref(''),
  selected = ref<Meta>(),
  months = ref(12)
const series = ref<Point[]>([]),
  unit = ref(''),
  error = ref(''),
  catalogError = ref(''),
  busy = ref(false)
const ranges = [1, 3, 6, 12, 36, 0],
  labels = ['1个月', '3个月', '6个月', '1年', '3年', '全部']
const title = '商品期货日成交额'
const query = computed(() => search.value.trim().toLowerCase())
const groups = computed(() => {
  const map = new Map<string, Meta[]>()
  for (const m of catalog.value) {
    if (![m.display_name, m.sheet_code, m.indicator_name].join(' ').toLowerCase().includes(query.value))
      continue
    if (!map.has(m.sheet_code)) map.set(m.sheet_code, [])
    map.get(m.sheet_code)!.push(m)
  }
  return [...map]
})
async function loadCatalog() {
  catalogError.value = ''
  try {
    catalog.value = (await fetchJson<Result<Meta>>('/api/v1/economic-indicators?limit=1000')).items
  } catch {
    catalogError.value = '重试加载指标目录'
  }
}
void loadCatalog()
const retry = ref(0)
watch(
  [selected, retry],
  async ([meta], _, cleanup) => {
    const ctrl = new AbortController()
    cleanup(() => ctrl.abort())
    busy.value = true
    error.value = ''
    series.value = []
    unit.value = ''
    try {
      const options = { signal: ctrl.signal }
      let data: Point[], total: number
      if (meta) {
        const res = await fetchJson<Result<{ trade_date: string; value: number }>>(
          '/api/v1/economic-indicators/' + meta.indicator_id + '/series?limit=100000',
          options,
        )
        data = res.items.map((r) => [r.trade_date, r.value])
        total = res.total
        if (!ctrl.signal.aborted) unit.value = meta.unit || ''
      } else {
        const res = await fetchJson<Result<{ trade_date: string; turnover: number; unit: string }>>(
          '/api/v1/futures/turnover?limit=10000',
          options,
        )
        if (new Set(res.items.map((p) => p.unit)).size > 1) throw Error('成交额单位不一致')
        data = res.items.map((r) => [r.trade_date, r.turnover])
        total = res.total
        if (!ctrl.signal.aborted) unit.value = res.items[0]?.unit || ''
      }
      if (data.length !== total || data.some(([, v]) => !Number.isFinite(v)))
        throw Error('序列数据不完整')
      if (!ctrl.signal.aborted) series.value = data.sort((a, b) => a[0].localeCompare(b[0]))
    } catch (e) {
      if (!ctrl.signal.aborted) error.value = e instanceof Error ? e.message : '加载失败'
    } finally {
      if (!ctrl.signal.aborted) busy.value = false
    }
  },
  { immediate: true },
)
function display(value: number) {
  return selected.value ? numberText(value) : value.toFixed(2)
}
const stats = computed(() => summarize(series.value, months.value))
</script>
<template>
  <aside class="macro-rail">
    <el-input v-model="search" clearable placeholder="搜索指标" />
    <template v-if="title.includes(query)"
      ><h4>商品期货</h4>
      <button :aria-pressed="!selected" @click="selected = undefined">日成交额</button></template
    >
    <h4>衍生指标</h4>
    <button v-if="catalogError" @click="loadCatalog">{{ catalogError }}</button>
    <p v-if="query && !groups.length && !title.includes(query)">无匹配指标</p>
    <details v-for="[key, items] in groups" :key="key" :open="!!query || selected?.sheet_code === key">
      <summary>{{ key }}</summary>
      <button
        v-for="item in items"
        :key="item.indicator_id"
        :aria-pressed="selected?.indicator_id === item.indicator_id"
        @click="selected = item"
      >
        {{ item.indicator_name || item.display_name }}
      </button>
    </details>
  </aside>
  <div v-loading="busy" class="macro-data">
    <h2>{{ selected?.indicator_name || selected?.display_name || title }}</h2>
    <button v-if="error" @click="retry++">{{ error }} · 重试</button>
    <template v-else-if="stats">
      <div class="macro-quote">
        <strong :title="String(stats.value)">{{ display(stats.value) }} {{ unit }}</strong>
        <span
          v-if="stats.change != null && !selected"
          :style="{
            color: stats.change > 0 ? 'var(--up)' : stats.change < 0 ? 'var(--down)' : 'inherit',
          }"
          title="较上一交易日"
          >{{ stats.change > 0 ? '+' : '' }}{{ stats.change.toFixed(2) }}%</span
        >
        <time>{{ stats.date }}</time>
      </div>
      <div class="macro-choice">
        <button v-for="(m, i) in ranges" :key="m" :aria-pressed="months === m" @click="months = m">
          {{ labels[i] }}
        </button>
      </div>
      <MacroCurve :points="stats.window" />
      <div class="macro-stats">
        <div>
          区间最高<span>{{ display(stats.high) }} {{ unit }}</span>
        </div>
        <div>
          区间最低<span>{{ display(stats.low) }} {{ unit }}</span>
        </div>
        <div>
          区间均值<span>{{ display(stats.mean) }} {{ unit }}</span>
        </div>
        <div v-if="!selected || selected.frequency">
          数据频率<span>{{ selected?.frequency || '日频' }}</span>
        </div>
        <div v-else>
          区间记录<span>{{ stats.window.length }} 条</span>
        </div>
      </div>
      <p v-if="selected?.source_name">{{ selected.source_name }}</p>
    </template>
    <p v-else-if="!busy">暂无数据</p>
  </div>
</template>
