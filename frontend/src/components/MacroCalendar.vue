<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getCalendarEvents } from '@/api/calendar'
import type { CalendarEvent } from '@/types/calendar'
import { countries, shiftDay, shiftMonth } from '@/utils/macro'
const day = ref(''),
  mode = ref('月'),
  keyword = ref(''),
  country = ref(0),
  rows = ref<CalendarEvent[]>([])
const error = ref(''),
  busy = ref(false),
  retry = ref(0)
const period = computed(() => {
  const d = day.value
  if (!d) return null
  if (mode.value === '日') return [d, d]
  if (mode.value === '周') {
    const start = shiftDay(d, -((new Date(d + 'T00:00:00Z').getUTCDay() + 6) % 7))
    return [start, shiftDay(start, 6)]
  }
  const start = d.slice(0, 7) + '-01'
  return [start, shiftDay(shiftMonth(start, 1), -1)]
})
function move(step: number) {
  if (day.value)
    day.value =
      mode.value === '月'
        ? shiftMonth(day.value, step)
        : shiftDay(day.value, step * (mode.value === '周' ? 7 : 1))
}
watch(
  [period, retry],
  async ([range], _, cleanup) => {
    const ctrl = new AbortController(),
      signal = ctrl.signal
    cleanup(() => ctrl.abort())
    error.value = ''
    busy.value = true
    rows.value = []
    try {
      if (!range) {
        const { total } = await getCalendarEvents({ limit: 1 }, signal)
        if (total) {
          const last = await getCalendarEvents({ limit: 1, offset: total - 1 }, signal)
          if (!signal.aborted) day.value = last.items[0]?.occur_date || ''
        }
        return
      }
      const [start, end] = range
      const all: CalendarEvent[] = []
      while (!signal.aborted) {
        const result = await getCalendarEvents({ start, end, offset: all.length, limit: 1000 }, signal)
        all.push(...result.items)
        if (all.length >= result.total) break
        if (!result.items.length) throw Error('日历数据不完整')
      }
      if (!signal.aborted) rows.value = all
    } catch (e) {
      if (!signal.aborted) error.value = e instanceof Error ? e.message : '日历加载失败'
    } finally {
      if (!signal.aborted) busy.value = false
    }
  },
  { immediate: true },
)
const options = computed(() =>
  [
    ...new Set([142, 502, 116, 304, 303, ...rows.value.map((e) => e.home_country), country.value]),
  ].filter(Boolean),
)
const groups = computed(() => {
  const result = new Map<string, CalendarEvent[]>()
  for (const e of rows.value) {
    if (country.value && country.value !== e.home_country) continue
    if (!e.indicator_name.toLowerCase().includes(keyword.value.trim().toLowerCase())) continue
    if (!result.has(e.occur_date)) result.set(e.occur_date, [])
    result.get(e.occur_date)!.push(e)
  }
  return [...result].reverse()
})
function label(date: string) {
  return new Date(date + 'T00:00:00Z').toLocaleDateString('zh-CN', {
    month: 'long',
    day: 'numeric',
    weekday: 'long',
    timeZone: 'UTC',
  })
}
function tone(e: CalendarEvent) {
  const a = e.indicator_fact,
    b = e.indicator_forecast
  return a == null || b == null || a === b ? 'inherit' : a > b ? 'var(--up)' : 'var(--down)'
}
</script>
<template>
  <aside class="macro-rail">
    <h4>国家与地区</h4>
    <button :aria-pressed="!country" @click="country = 0">全部</button>
    <button v-for="id in options" :key="id" :aria-pressed="country === id" @click="country = id">
      {{ countries[id] || '代码 ' + id }}
    </button>
  </aside>
  <div class="macro-data" v-loading="busy">
    <div class="macro-headline">
      <button aria-label="上一期" @click="move(-1)">‹</button>
      <el-date-picker
        v-model="day"
        :clearable="false"
        type="date"
        value-format="YYYY-MM-DD"
        :format="mode === '月' ? 'YYYY年M月' : 'YYYY年M月D日'"
      />
      <button aria-label="下一期" @click="move(1)">›</button>
      <el-input v-model="keyword" clearable placeholder="搜索经济指标" />
      <div class="macro-choice">
        <button v-for="m in ['日', '周', '月']" :key="m" :aria-pressed="mode === m" @click="mode = m">
          {{ m }}
        </button>
      </div>
    </div>
    <button v-if="error" @click="retry++">{{ error }} · 重试</button>
    <div v-else :key="day + mode + country + keyword" class="macro-table">
      <table>
        <thead>
          <tr>
            <th title="原始日历计划时间，非实际发布时间">计划时间</th>
            <th>国家/地区</th>
            <th>经济指标</th>
            <th title="红色高于预测，绿色低于预测">实际值</th>
            <th>预测值</th>
            <th>前值</th>
          </tr>
        </thead>
        <tbody v-for="[date, events] in groups" :key="date">
          <tr>
            <th colspan="6">{{ label(date) }}</th>
          </tr>
          <tr v-for="e in events" :key="e.event_id">
            <td>{{ e.occur_time || '—' }}</td>
            <td :title="String(e.home_country)">{{ countries[e.home_country] || e.home_country }}</td>
            <td>{{ e.indicator_name }}</td>
            <td :style="{ color: tone(e) }">{{ e.fact_raw ?? e.indicator_fact ?? '—' }}</td>
            <td>{{ e.forecast_raw ?? e.indicator_forecast ?? '—' }}</td>
            <td>{{ e.former_raw ?? e.indicator_former ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!busy && !groups.length">该时段暂无匹配事件</p>
    </div>
  </div>
</template>
