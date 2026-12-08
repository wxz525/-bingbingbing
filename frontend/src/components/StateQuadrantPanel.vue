<script setup lang="ts">
import { computed } from 'vue'

import { periodStats, rollingStateSamples, type Point, type StateSample } from '@/utils/marketOverview'
const props = withDefaults(
  defineProps<{
    points: Point[]
    assetName?: string
    rangeLabel?: string
    field?: string
  }>(),
  { assetName: '', rangeLabel: '', field: 'close' },
)

const inverted = computed(() => props.field === 'yield')
const positiveSideLabel = computed(() => (inverted.value ? '下跌' : '上涨'))
const negativeSideLabel = computed(() => (inverted.value ? '上涨' : '下跌'))

const WIDTH = 720
const HEIGHT = 360
const PAD = { left: 58, right: 24, top: 26, bottom: 42 }

const samples = computed<StateSample[]>(() => rollingStateSamples(props.points, 40, 4))

const medianVol = computed(() => {
  const list = samples.value.map((item) => item.volatility).sort((a, b) => a - b)
  return list.length ? list[Math.floor(list.length / 2)] : null
})

const quadrant = computed(() => {
  const list = samples.value
  if (list.length < 3) {
    return null
  }
  const changes = list.map((item) => item.changePct)
  const vols = list.map((item) => item.volatility)
  const xMin = Math.min(...changes, 0)
  const xMax = Math.max(...changes, 0)
  const yMin = Math.min(...vols)
  const yMax = Math.max(...vols)
  const xSpan = xMax - xMin || 0.01
  const ySpan = yMax - yMin || 0.005
  const plotWidth = WIDTH - PAD.left - PAD.right
  const plotHeight = HEIGHT - PAD.top - PAD.bottom

  const xFor = (value: number) =>
    PAD.left + ((value - xMin + xSpan * 0.06) / (xSpan * 1.12)) * plotWidth
  const yFor = (value: number) =>
    PAD.top + (1 - (value - yMin + ySpan * 0.08) / (ySpan * 1.16)) * plotHeight

  const points = list.map((sample) => ({
    x: xFor(sample.changePct),
    y: yFor(sample.volatility),
    sample,
  }))
  const path = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)},${point.y.toFixed(1)}`)
    .join(' ')
  const latest = points[points.length - 1]
  const median = medianVol.value ?? 0
  const zeroX = xFor(0)
  const medianY = yFor(median)

  return {
    path,
    points,
    latest,
    zeroX,
    medianY,
    left: PAD.left,
    right: WIDTH - PAD.right,
    top: PAD.top,
    bottom: HEIGHT - PAD.bottom,
    xTickLabels: [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
      const value = xMin + (xMax - xMin) * ratio
      return { x: xFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
    yTickLabels: [0, 0.5, 1].map((ratio) => {
      const value = yMin + (yMax - yMin) * ratio
      return { y: yFor(value), text: `${(value * 100).toFixed(0)}%` }
    }),
  }
})

const latestTrend = computed(() => {
  const latest = samples.value[samples.value.length - 1]
  const median = medianVol.value
  if (!latest || median === null) {
    return ''
  }
  return `${latest.changePct >= 0 ? positiveSideLabel.value : negativeSideLabel.value} · ${latest.volatility >= median ? '高波动' : '低波动'}`
})

const rangeText = computed(() => {
  const stats = periodStats(props.points)
  return stats ? `${stats.firstDate} ~ ${stats.lastDate} · ${stats.count} 个交易日` : ''
})
</script>

<template>
  <section class="quadrant-panel">
    <div class="quadrant-panel__head">
      <div>
        <h3 class="quadrant-panel__title">历史状态象限</h3>
        <p class="quadrant-panel__hint">
          横轴为滚动 40 日区间涨跌，纵轴为 40 日年化波动率；仅描述历史行情分布，不代表市场状态模型预测。
          <span v-if="inverted" class="quadrant-panel__note">
            该标的为收益率类，已按债券价格方向标注：收益率下行记为上涨，收益率上行记为下跌。
          </span>
        </p>
      </div>
      <div class="quadrant-panel__meta">
        <span v-if="latestTrend" class="quadrant-panel__current">{{ latestTrend }}</span>
        <span class="data-hint">{{ rangeText }}</span>
      </div>
    </div>

    <div v-if="!quadrant" class="quadrant-panel__empty">
      所选区间内样本不足，暂无法绘制状态象限
    </div>
    <svg
      v-else
      :viewBox="`0 0 ${WIDTH} ${HEIGHT}`"
      class="quadrant"
      role="img"
      :aria-label="`${assetName} 趋势与波动象限`"
    >
      <rect
        :x="quadrant.zeroX"
        :y="quadrant.top"
        :width="quadrant.right - quadrant.zeroX"
        :height="quadrant.medianY - quadrant.top"
        :class="['quadrant__zone', inverted ? 'quadrant__zone--down-high' : 'quadrant__zone--up-high']"
      />
      <rect
        :x="quadrant.left"
        :y="quadrant.top"
        :width="quadrant.zeroX - quadrant.left"
        :height="quadrant.medianY - quadrant.top"
        :class="['quadrant__zone', inverted ? 'quadrant__zone--up-high' : 'quadrant__zone--down-high']"
      />
      <rect
        :x="quadrant.zeroX"
        :y="quadrant.medianY"
        :width="quadrant.right - quadrant.zeroX"
        :height="quadrant.bottom - quadrant.medianY"
        :class="['quadrant__zone', inverted ? 'quadrant__zone--down-low' : 'quadrant__zone--up-low']"
      />
      <rect
        :x="quadrant.left"
        :y="quadrant.medianY"
        :width="quadrant.zeroX - quadrant.left"
        :height="quadrant.bottom - quadrant.medianY"
        :class="['quadrant__zone', inverted ? 'quadrant__zone--up-low' : 'quadrant__zone--down-low']"
      />

      <line :x1="quadrant.zeroX" :x2="quadrant.zeroX" :y1="quadrant.top" :y2="quadrant.bottom" class="quadrant__axis" />
      <line :x1="quadrant.left" :x2="quadrant.right" :y1="quadrant.medianY" :y2="quadrant.medianY" class="quadrant__axis quadrant__axis--dashed" />

      <text :x="quadrant.right - 8" :y="quadrant.top + 18" class="quadrant__zone-label" text-anchor="end">{{ positiveSideLabel }} · 高波动</text>
      <text :x="quadrant.right - 8" :y="quadrant.bottom - 8" class="quadrant__zone-label" text-anchor="end">{{ positiveSideLabel }} · 低波动</text>
      <text :x="quadrant.left + 8" :y="quadrant.top + 18" class="quadrant__zone-label">{{ negativeSideLabel }} · 高波动</text>
      <text :x="quadrant.left + 8" :y="quadrant.bottom - 8" class="quadrant__zone-label">{{ negativeSideLabel }} · 低波动</text>

      <path :d="quadrant.path" class="quadrant__path" />
      <circle
        v-for="(point, index) in quadrant.points"
        :key="`p-${index}`"
        :cx="point.x"
        :cy="point.y"
        r="2.2"
        class="quadrant__dot"
      />
      <circle :cx="quadrant.latest.x" :cy="quadrant.latest.y" r="5.5" class="quadrant__current-dot" />
      <text
        :x="quadrant.latest.x"
        :y="quadrant.latest.y - 12"
        class="quadrant__current-label"
        text-anchor="middle"
      >
        当前
      </text>

      <line :x1="quadrant.left" :x2="quadrant.right" :y1="quadrant.bottom" :y2="quadrant.bottom" class="quadrant__base" />
      <line :x1="quadrant.left" :x2="quadrant.left" :y1="quadrant.top" :y2="quadrant.bottom" class="quadrant__base" />

      <text
        v-for="(tick, index) in quadrant.xTickLabels"
        :key="`x-${index}`"
        :x="tick.x"
        :y="quadrant.bottom + 22"
        class="quadrant__tick"
        text-anchor="middle"
      >
        {{ tick.text }}
      </text>
      <text
        v-for="(tick, index) in quadrant.yTickLabels"
        :key="`y-${index}`"
        :x="quadrant.left - 10"
        :y="tick.y + 4"
        class="quadrant__tick"
        text-anchor="end"
      >
        {{ tick.text }}
      </text>
      <text :x="quadrant.right" :y="HEIGHT - 8" class="quadrant__axis-name" text-anchor="end">
        横轴：滚动 40 日区间涨跌{{ inverted ? '（按价格方向）' : '' }} / 纵轴：年化波动率
      </text>
    </svg>
  </section>
</template>

<style scoped>
.quadrant-panel {
  margin-top: 16px;
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
}

.quadrant-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.quadrant-panel__title {
  margin: 4px 0 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.quadrant-panel__hint {
  margin: 6px 0 0;
  max-width: 640px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.quadrant-panel__note {
  display: block;
  margin-top: 4px;
  color: var(--text-secondary);
}

.quadrant-panel__meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.quadrant-panel__current {
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--select-bg);
  color: var(--select-text);
  font-size: var(--fs-aux);
  font-weight: 600;
}

.quadrant-panel__empty {
  padding: 40px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.quadrant {
  display: block;
  width: 100%;
  height: auto;
}

.quadrant__zone {
  opacity: 1;
}

.quadrant__zone--up-high {
  fill: var(--scenario-up-high);
}

.quadrant__zone--up-low {
  fill: var(--scenario-up-low);
}

.quadrant__zone--down-low {
  fill: var(--scenario-down-low);
}

.quadrant__zone--down-high {
  fill: var(--scenario-down-high);
}

.quadrant__axis {
  stroke: var(--chart-zero);
  stroke-width: 1;
}

.quadrant__axis--dashed {
  stroke-dasharray: 5 4;
}

.quadrant__base {
  stroke: var(--border-strong);
  stroke-width: 1;
}

.quadrant__zone-label {
  fill: var(--text-muted);
  font-size: 13px;
}

.quadrant__tick {
  fill: var(--chart-axis);
  font-size: 14px;
}

.quadrant__axis-name {
  fill: var(--text-muted);
  font-size: 13px;
}

.quadrant__path {
  fill: none;
  stroke: var(--text-muted);
  stroke-width: 1.4;
  stroke-opacity: 0.55;
}

.quadrant__dot {
  fill: var(--text-muted);
  fill-opacity: 0.5;
}

.quadrant__current-dot {
  fill: var(--select-border);
  stroke: var(--bg-panel-2);
  stroke-width: 2;
}

.quadrant__current-label {
  fill: var(--select-text);
  font-size: 13px;
  font-weight: 600;
}
</style>
