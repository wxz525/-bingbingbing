<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { getSentimentSeries, listNews } from '@/api/news'
import { shiftDay, type Point } from '@/utils/macro'
import type { NewsListItem } from '@/types/news'
import MacroCurve from './MacroCurve.vue'
const props = defineProps<{ topics: { value: string; label: string }[]; end?: string | null }>()
defineEmits<{ open: [item: NewsListItem] }>()
const key = ref('macro'),
  days = ref(30),
  page = ref(1),
  points = ref<Point[]>([])
const rows = ref<NewsListItem[]>([]),
  total = ref(0),
  error = ref(''),
  busy = ref(false)
const range = computed(() =>
  props.end ? { start: shiftDay(props.end, 1 - days.value), end: props.end } : null,
)
const retry = ref(0)
watch(
  [range, key],
  () => {
    page.value = 1
  },
  { flush: 'sync' },
)
watch(
  [range, key, page, retry],
  async ([period, topic, n], _, cleanup) => {
    if (!period) return
    const ctrl = new AbortController()
    cleanup(() => ctrl.abort())
    busy.value = true
    error.value = ''
    rows.value = []
    points.value = []
    total.value = 0
    try {
      const [trend, events] = await Promise.all([
        getSentimentSeries({ ...period, topic, bucket: 'day' }, ctrl.signal),
        listNews({ ...period, topics: [topic], page: n, pageSize: 10 }, ctrl.signal),
      ])
      if (ctrl.signal.aborted) return
      const counts = new Map(trend.points.map((p) => [p.date, p.total]))
      points.value = Array.from({ length: days.value }, (_, i) => {
        const d = shiftDay(period.start, i)
        return [d, counts.get(d) ?? 0] as Point
      })
      rows.value = events.items
      total.value = events.total
    } catch (e) {
      if (!ctrl.signal.aborted) error.value = e instanceof Error ? e.message : '加载失败'
    } finally {
      if (!ctrl.signal.aborted) busy.value = false
    }
  },
  { immediate: true },
)
</script>
<template>
  <aside class="macro-rail">
    <h4>主题</h4>
    <button v-for="t in topics" :key="t.value" :aria-pressed="key === t.value" @click="key = t.value">
      {{ t.label }}
    </button>
  </aside>
  <div class="macro-data" v-loading="busy">
    <div class="macro-headline">
      <h2>{{ topics.find((t) => t.value === key)?.label }}</h2>
      <div class="macro-choice">
        <button v-for="n in [7, 30, 90]" :key="n" :aria-pressed="days === n" @click="days = n">
          近{{ n }}天
        </button>
      </div>
    </div>
    <button v-if="error" @click="retry++">{{ error }} · 重试</button>
    <p v-else-if="!range">暂无新闻日期范围</p>
    <template v-else-if="!busy">
      <h3>主题热度（新闻条数）</h3>
      <MacroCurve v-if="total" :points="points" gold />
      <h3>相关事件</h3>
      <button v-for="item in rows" :key="item.id" class="macro-event" @click="$emit('open', item)">
        <time>{{ item.published_at_beijing || item.date }}</time
        ><span>{{ item.title }}</span
        ><span>{{ item.source }}</span>
      </button>
      <p v-if="!total">该时间段暂无相关新闻</p>
      <el-pagination
        v-if="total > 10"
        layout="prev,pager,next"
        :pager-count="5"
        :current-page="page"
        :total="total"
        @current-change="page = $event"
      />
    </template>
  </div>
</template>
