<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { numberText, type Point } from '@/utils/macro'
const props = defineProps<{ points: Point[]; gold?: boolean }>()
const cursor = ref<number>()
watch(
  () => props.points,
  () => (cursor.value = undefined),
)
const plot = computed(() => {
  const data = props.points
  const values = data.map((p) => p[1])
  const min = Math.min(...values),
    max = Math.max(...values)
  const pad = (max - min) * 0.09 || Math.abs(max) * 0.05 || 1
  const bottom = props.gold ? 0 : min - pad
  const span = props.gold ? Math.max(4, Math.ceil(max / 4) * 4) : max - min + 2 * pad
  const x = (i: number) => (data.length === 1 ? 500 : (i / (data.length - 1)) * 1000)
  const y = (v: number) => 300 - ((v - bottom) / span) * 300
  const path = data.map(([, v], i) => x(i).toFixed(2) + ',' + y(v).toFixed(2)).join(' ')
  const count = Math.min(5, data.length)
  const dates = Array.from(
    { length: count },
    (_, i) => data[Math.round((i * (data.length - 1)) / Math.max(count - 1, 1))][0],
  )
  const ticks = Array.from({ length: 5 }, (_, i) =>
    numberText(
      Number(
        (bottom + (span * (4 - i)) / 4).toFixed(
          Math.max(0, Math.min(12, 2 - Math.floor(Math.log10(span)))),
        ),
      ),
    ),
  )
  return { path, ticks, dates, x, y }
})
function move(e: PointerEvent) {
  const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
  cursor.value = Math.round(
    Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)) * (props.points.length - 1),
  )
}
const current = computed(() => props.points[cursor.value ?? -1])
</script>
<template>
  <div v-if="points.length" class="curve" :style="{ color: gold ? '#d9b779' : 'var(--up)' }">
    <svg
      viewBox="0 0 1000 300"
      preserveAspectRatio="none"
      @pointermove="move"
      @pointerleave="cursor = undefined"
    >
      <defs>
        <linearGradient :id="gold ? 'heat-fill' : 'macro-fill'" x2="0" y2="1">
          <stop stop-color="currentColor" stop-opacity=".32" />
          <stop offset="1" stop-color="currentColor" stop-opacity=".01" />
        </linearGradient>
      </defs>
      <path v-for="i in 5" :key="i" :d="'M0 ' + (i - 1) * 75 + 'H1000'" stroke="var(--border)" />
      <polygon
        :points="'0,300 ' + plot.path + ' 1000,300'"
        :fill="gold ? 'url(#heat-fill)' : 'url(#macro-fill)'"
        v-if="points.length > 1"
      />
      <polyline
        :points="plot.path"
        stroke="currentColor"
        fill="none"
        stroke-width="2"
        vector-effect="non-scaling-stroke"
      />
      <circle v-if="points.length === 1" cx="500" :cy="plot.y(points[0][1])" r="5" fill="currentColor" />
      <path
        v-if="cursor != null"
        :d="'M' + plot.x(cursor) + ' 0v300'"
        stroke="currentColor"
        stroke-dasharray="4 4"
      />
    </svg>
    <div class="ticks">
      <span v-for="(t, i) in plot.ticks" :key="i">{{ t }}</span>
    </div>
    <div class="dates">
      <span v-for="d in plot.dates" :key="d">{{ d }}</span>
    </div>
    <output v-if="current">{{ current[0] }}　{{ current[1] }}</output>
  </div>
</template>
<style scoped>
.curve {
  position: relative;
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 12px;
  margin: 32px 0;
  font-variant-numeric: tabular-nums;
}
svg {
  width: 100%;
  height: clamp(220px, 32vh, 430px);
  overflow: visible;
}
.ticks,
.dates {
  display: flex;
  justify-content: space-between;
  color: var(--text-muted);
  font-size: clamp(14px, 1vw, 18px);
}
.ticks {
  flex-direction: column;
  margin: -0.7em 0;
  text-align: right;
}
output {
  position: absolute;
  top: 6px;
  left: 8px;
  background: var(--bg-page);
  padding: 6px;
  pointer-events: none;
  color: var(--text-primary);
}
@media (max-width: 760px) {
  .dates span:not(:first-child, :last-child) {
    display: none;
  }
}
</style>
