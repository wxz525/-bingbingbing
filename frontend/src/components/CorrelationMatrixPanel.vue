<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { getMarketSeries } from '@/api/market'
import { useTheme } from '@/composables/useTheme'
import { isAbortError } from '@/utils/format'
import {
  alignReturns,
  correlation,
  pairwiseCorrelations,
  validPoints,
  type AlignedSeries,
  type Point,
} from '@/utils/marketOverview'

const CORE_ASSETS = [
  '沪深300',
  '中证500',
  '创业板指',
  '恒生指数',
  '标普500',
  '纳斯达克100',
  'COMEX黄金期货',
]

type RangeKey = '3m' | '1y' | '3y'

const RANGES: { key: RangeKey; label: string; days: number }[] = [
  { key: '3m', label: '近 3 月', days: 92 },
  { key: '1y', label: '近 1 年', days: 366 },
  { key: '3y', label: '近 3 年', days: 1096 },
]

const props = withDefaults(
  defineProps<{
    /** 仅使用指定日期的收益样本（用于情境相关性） */
    restrictDates?: string[] | null
    /** 当前研究范围的说明，例如情境名称 */
    scopeLabel?: string
    /** 情境模式下隐藏滚动相关性 */
    showRolling?: boolean
  }>(),
  { restrictDates: null, scopeLabel: '', showRolling: true },
)

const { isDark } = useTheme()

const selected = ref<string[]>([...CORE_ASSETS])
const range = ref<RangeKey>('1y')
const seriesMap = ref<Record<string, Point[]>>({})
const loading = ref(true)
const errorMessage = ref('')
const activePair = ref<{ a: string; b: string } | null>(null)

let controller: AbortController | null = null

const rangeDays = computed(() => RANGES.find((item) => item.key === range.value)?.days ?? 366)

function sliceByDays(points: Point[], days: number): Point[] {
  if (!points.length) {
    return []
  }
  const lastDate = Date.parse(points[points.length - 1][0])
  const cutoff = lastDate - days * 24 * 60 * 60 * 1000
  const index = points.findIndex((point) => Date.parse(point[0]) >= cutoff)
  return index <= 0 ? points : points.slice(index)
}

async function loadSeries(signal: AbortSignal): Promise<void> {
  const missing = selected.value.filter((name) => !seriesMap.value[name])
  if (!missing.length) {
    return
  }
  const responses = await Promise.all(
    missing.map((name) => getMarketSeries(name, signal).catch(() => null)),
  )
  const next = { ...seriesMap.value }
  responses.forEach((item, index) => {
    if (item) {
      next[missing[index]] = validPoints(item.points)
    }
  })
  seriesMap.value = next
}

async function load(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''
  try {
    await loadSeries(signal)
    if (!aligned.value) {
      errorMessage.value = '所选资产共同交易日样本不足，暂无法计算相关性'
    }
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    errorMessage.value = error instanceof Error ? error.message : '相关性数据加载失败'
  } finally {
    if (!signal.aborted) {
      loading.value = false
    }
  }
}

onMounted(load)

onBeforeUnmount(() => {
  controller?.abort()
})

watch([selected, range], () => {
  activePair.value = null
  void load()
})

watch(
  () => props.restrictDates,
  () => {
    activePair.value = null
  },
)

function toggleAsset(name: string): void {
  if (selected.value.includes(name)) {
    if (selected.value.length <= 2) {
      return
    }
    selected.value = selected.value.filter((item) => item !== name)
    return
  }
  selected.value = [...selected.value, name]
}

const aligned = computed<AlignedSeries | null>(() => {
  const names = CORE_ASSETS.filter((name) => selected.value.includes(name) && seriesMap.value[name])
  if (names.length < 2) {
    return null
  }
  const base = alignReturns(
    names.map((name) => ({ name, points: sliceByDays(seriesMap.value[name], rangeDays.value) })),
    40,
  )
  if (!base) {
    return null
  }
  const filter = props.restrictDates
  if (!filter || !filter.length) {
    return base
  }
  const allowed = new Set(filter)
  const indices = base.dates
    .map((date, index) => (allowed.has(date) ? index : -1))
    .filter((index) => index >= 0)
  if (indices.length < 20) {
    return null
  }
  const returns: Record<string, number[]> = {}
  for (const name of Object.keys(base.returns)) {
    returns[name] = indices.map((index) => base.returns[name][index])
  }
  return { dates: indices.map((index) => base.dates[index]), returns }
})

const names = computed(() => (aligned.value ? Object.keys(aligned.value.returns) : []))

const matrix = computed(() => {
  const data = aligned.value
  if (!data) {
    return []
  }
  return names.value.map((rowName) =>
    names.value.map((colName) => {
      if (rowName === colName) {
        return 1
      }
      return correlation(data.returns[rowName], data.returns[colName])
    }),
  )
})

const pairList = computed(() => {
  const data = aligned.value
  if (!data) {
    return []
  }
  return pairwiseCorrelations(data).slice(0, 5)
})

watch(
  pairList,
  (list) => {
    if (!activePair.value && list.length) {
      activePair.value = { a: list[0].a, b: list[0].b }
    }
  },
  { immediate: true },
)

const activePairLabel = computed(() =>
  activePair.value ? `${activePair.value.a} × ${activePair.value.b}` : '--',
)

const activeCorrelation = computed(() => {
  const pair = activePair.value
  const data = aligned.value
  if (!pair || !data) {
    return null
  }
  return correlation(data.returns[pair.a], data.returns[pair.b])
})

interface RollingPoint {
  date: string
  value: number
}

const ROLLING_WINDOW = 60

const rollingSeries = computed<RollingPoint[]>(() => {
  const pair = activePair.value
  const data = aligned.value
  if (!pair || !data) {
    return []
  }
  const a = data.returns[pair.a]
  const b = data.returns[pair.b]
  const points: RollingPoint[] = []
  for (let end = ROLLING_WINDOW; end <= a.length; end += 3) {
    const value = correlation(a.slice(end - ROLLING_WINDOW, end), b.slice(end - ROLLING_WINDOW, end))
    if (value !== null) {
      points.push({ date: data.dates[end - 1], value })
    }
  }
  return points
})

const CHART_W = 720
const CHART_H = 240
const PAD = { left: 52, right: 18, top: 18, bottom: 32 }
const plotWidth = CHART_W - PAD.left - PAD.right
const plotHeight = CHART_H - PAD.top - PAD.bottom

const rollingPath = computed(() =>
  rollingSeries.value
    .map((point, index) => {
      const x = PAD.left + (index / Math.max(1, rollingSeries.value.length - 1)) * plotWidth
      const y = PAD.top + ((1 - (point.value + 1) / 2) * plotHeight)
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' '),
)

const rollingTicks = computed(() =>
  [1, 0.5, 0, -0.5, -1].map((value) => ({
    value,
    y: PAD.top + ((1 - (value + 1) / 2) * plotHeight),
  })),
)

const rollingXLabels = computed(() => {
  const list = rollingSeries.value
  if (!list.length) {
    return []
  }
  const ratios = [0, 0.5, 1]
  return ratios.map((ratio) => {
    const index = Math.round((list.length - 1) * ratio)
    return {
      date: list[index].date,
      x: PAD.left + (index / Math.max(1, list.length - 1)) * plotWidth,
    }
  })
})

type Rgb = [number, number, number]

/** 面板底色，用于把半透明相关系数色与底色合成实际背景 */
const PANEL_BG: Record<'light' | 'dark', Rgb> = {
  light: [247, 247, 247],
  dark: [17, 17, 17],
}

function mixColor(base: Rgb, color: Rgb, alpha: number): Rgb {
  return [
    base[0] * (1 - alpha) + color[0] * alpha,
    base[1] * (1 - alpha) + color[1] * alpha,
    base[2] * (1 - alpha) + color[2] * alpha,
  ]
}

function relativeLuminance(color: Rgb): number {
  const channel = (value: number) => {
    const ratio = value / 255
    return ratio <= 0.03928 ? ratio / 12.92 : ((ratio + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(color[0]) + 0.7152 * channel(color[1]) + 0.0722 * channel(color[2])
}

function contrastRatio(left: number, right: number): number {
  const lighter = Math.max(left, right)
  const darker = Math.min(left, right)
  return (lighter + 0.05) / (darker + 0.05)
}

/** 根据实际背景亮度选择黑/白数字，深浅主题共用同一套对比度判断 */
function readableTextColor(background: Rgb): string {
  const luminance = relativeLuminance(background)
  return contrastRatio(luminance, 0) >= contrastRatio(luminance, 1) ? '#000000' : '#ffffff'
}

function cellStyle(value: number | null): { background: string; color?: string } {
  if (value === null) {
    return { background: 'transparent' }
  }
  const base = isDark.value ? PANEL_BG.dark : PANEL_BG.light
  const alpha = 0.1 + Math.abs(value) * 0.72
  if (Math.abs(value) < 0.08) {
    const gray: Rgb = isDark.value ? [140, 140, 140] : [120, 120, 120]
    const grayAlpha = isDark.value ? 0.16 : 0.12
    return {
      background: `rgba(${gray.join(',')},${grayAlpha})`,
      color: readableTextColor(mixColor(base, gray, grayAlpha)),
    }
  }
  const tone: Rgb =
    value > 0
      ? isDark.value
        ? [170, 133, 255]
        : [134, 85, 232]
      : isDark.value
        ? [0, 229, 195]
        : [0, 143, 149]
  return {
    background: `rgba(${tone.join(',')},${alpha})`,
    color: readableTextColor(mixColor(base, tone, alpha)),
  }
}

function cellText(value: number | null): string {
  return value === null ? '--' : value.toFixed(2)
}

function isActiveName(name: string): boolean {
  return !!activePair.value && (activePair.value.a === name || activePair.value.b === name)
}

function selectCell(a: string, b: string): void {
  if (a === b) {
    return
  }
  activePair.value = { a, b }
}

function corrTone(value: number | null): string {
  if (value === null) {
    return 'is-flat'
  }
  return value > 0.02 ? 'is-up' : value < -0.02 ? 'is-down' : 'is-flat'
}

const sampleCount = computed(() => (aligned.value ? aligned.value.dates.length : 0))
</script>

<template>
  <div class="corr">
    <div class="corr__toolbar">
      <div class="corr__assets">
        <span class="corr__label">研究资产</span>
        <div class="corr__chips">
          <button
            v-for="name in CORE_ASSETS"
            :key="name"
            type="button"
            class="corr-chip"
            :class="{ 'corr-chip--active': selected.includes(name) }"
            @click="toggleAsset(name)"
          >
            {{ name }}
          </button>
        </div>
      </div>
      <div class="corr__range">
        <button
          v-for="item in RANGES"
          :key="item.key"
          type="button"
          class="range-button"
          :class="{ 'range-button--active': range === item.key }"
          @click="range = item.key"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <div v-if="errorMessage" class="corr__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="load">重新加载</button>
    </div>

    <div class="corr__body">
      <section class="matrix-panel">
        <div class="matrix-panel__head">
          <h3 class="matrix-panel__title">资产相关性矩阵</h3>
          <span class="data-hint">
            日收益率 · 共同交易日 {{ sampleCount }} 个
            <template v-if="scopeLabel"> · {{ scopeLabel }}</template>
          </span>
        </div>

        <div v-if="activePair" class="matrix-panel__focus">
          <span class="matrix-panel__focus-label">当前研究</span>
          <span class="matrix-panel__focus-names">{{ activePair.a }} × {{ activePair.b }}</span>
          <span class="matrix-panel__focus-value">
            r = {{ activeCorrelation === null ? '--' : activeCorrelation.toFixed(2) }}
          </span>
          <span class="matrix-panel__focus-hint">样本 {{ sampleCount }} 个交易日</span>
        </div>

        <div v-if="loading" class="matrix-panel__loading">相关性计算中</div>
        <div v-else-if="matrix.length" class="matrix-scroll">
          <div class="matrix" :style="{ gridTemplateColumns: `120px repeat(${names.length}, minmax(64px, 1fr))` }">
            <div class="matrix__corner">资产</div>
            <div
              v-for="name in names"
              :key="`h-${name}`"
              class="matrix__head"
              :class="{ 'matrix__head--active': isActiveName(name) }"
            >
              {{ name }}
            </div>

            <template v-for="(row, rowIndex) in matrix" :key="`r-${names[rowIndex]}`">
              <div class="matrix__row-label" :class="{ 'matrix__row-label--active': isActiveName(names[rowIndex]) }">
                {{ names[rowIndex] }}
              </div>
              <button
                v-for="(value, colIndex) in row"
                :key="`c-${rowIndex}-${colIndex}`"
                type="button"
                class="matrix__cell"
                :class="{
                  'matrix__cell--diagonal': rowIndex === colIndex,
                  'matrix__cell--active':
                    activePair &&
                    ((activePair.a === names[rowIndex] && activePair.b === names[colIndex]) ||
                      (activePair.b === names[rowIndex] && activePair.a === names[colIndex])),
                }"
                :style="
                  rowIndex === colIndex
                    ? { background: 'var(--bg-panel-2)' }
                    : cellStyle(value)
                "
                @click="selectCell(names[rowIndex], names[colIndex])"
              >
                {{ cellText(value) }}
              </button>
            </template>
          </div>
        </div>
        <div v-else class="matrix-panel__loading">暂无可用数据</div>

        <div class="corr-legend">
          <div class="corr-legend__scale" role="img" aria-label="相关系数色标：-1 为青绿，0 为灰色，+1 为紫色">
            <span class="corr-legend__bar"></span>
            <div class="corr-legend__ticks">
              <span>−1</span>
              <span>0</span>
              <span>+1</span>
            </div>
          </div>
          <span class="corr-legend__note">青绿 = 负相关 · 灰色 = 接近零 · 紫色 = 正相关</span>
        </div>
      </section>

      <aside class="pair-panel">
        <h3 class="pair-panel__title">相关性最强组合</h3>
        <ul class="pair-list">
          <li v-for="pair in pairList" :key="`${pair.a}-${pair.b}`">
            <button
              type="button"
              class="pair-item"
              :class="{
                'pair-item--active':
                  activePair && activePair.a === pair.a && activePair.b === pair.b,
              }"
              @click="activePair = { a: pair.a, b: pair.b }"
            >
              <span class="pair-item__names">
                <span class="pair-item__name">{{ pair.a }}</span>
                <span class="pair-item__name">{{ pair.b }}</span>
              </span>
              <span class="pair-item__value" :class="corrTone(pair.value)">
                {{ pair.value.toFixed(2) }}
              </span>
            </button>
          </li>
          <li v-if="!pairList.length" class="pair-list__empty">暂无可用组合</li>
        </ul>
        <p class="pair-panel__note">
          按相关系数绝对值排序。相关系数仅描述历史同步程度，不代表因果关系，也不代表未来走势。
        </p>
      </aside>
    </div>

    <section v-if="showRolling" class="rolling">
      <div class="rolling__head">
        <div>
          <h3 class="rolling__title">滚动相关性</h3>
          <p class="rolling__subtitle">
            {{ activePairLabel }} · 窗口 {{ ROLLING_WINDOW }} 个交易日
            <span v-if="activeCorrelation !== null"> · 当前 {{ activeCorrelation.toFixed(2) }}</span>
          </p>
        </div>
        <span class="data-hint">点击矩阵单元格或右侧组合切换研究对象</span>
      </div>

      <div v-if="!rollingSeries.length" class="rolling__empty">样本不足，暂无法计算滚动相关性</div>
      <svg v-else :viewBox="`0 0 ${CHART_W} ${CHART_H}`" class="rolling-chart" role="img" aria-label="滚动相关性走势">
        <line
          v-for="tick in rollingTicks"
          :key="`rt-${tick.value}`"
          :x1="PAD.left"
          :x2="CHART_W - PAD.right"
          :y1="tick.y"
          :y2="tick.y"
          class="rolling-chart__grid"
          :class="{ 'rolling-chart__grid--zero': tick.value === 0 }"
        />
        <text
          v-for="tick in rollingTicks"
          :key="`rtl-${tick.value}`"
          :x="PAD.left - 10"
          :y="tick.y + 4"
          class="rolling-chart__tick"
          text-anchor="end"
        >
          {{ tick.value }}
        </text>
        <path :d="rollingPath" class="rolling-chart__line" />
        <text
          v-for="(label, index) in rollingXLabels"
          :key="`rx-${index}`"
          :x="label.x"
          :y="CHART_H - 10"
          class="rolling-chart__tick"
          text-anchor="middle"
        >
          {{ label.date }}
        </text>
      </svg>
    </section>
  </div>
</template>

<style scoped>
.corr {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.corr__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.corr__label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.corr__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
}

.corr-chip {
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
}

.corr-chip:hover {
  border-color: var(--hover-border);
  color: var(--hover-text);
  background: var(--hover-bg);
}

.corr-chip--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.corr__range {
  display: inline-flex;
}

.range-button {
  padding: 6px 14px;
  border: 1px solid var(--border);
  background: var(--bg-panel-2);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
}

.range-button + .range-button {
  margin-left: -1px;
}

.range-button:first-child {
  border-radius: var(--radius-control) 0 0 var(--radius-control);
}

.range-button:last-child {
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.range-button--active {
  position: relative;
  z-index: 1;
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.corr__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  border: 1px solid var(--up);
  border-radius: var(--radius-panel);
  background: var(--up-soft);
  font-size: var(--fs-small);
}

.corr__error p {
  margin: 0;
}

.link-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.corr__body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(260px, 0.34fr);
  gap: 20px;
  align-items: start;
}

.matrix-panel,
.pair-panel,
.rolling {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.matrix-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 14px;
}

.matrix-panel__title,
.pair-panel__title,
.rolling__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.matrix-panel__loading {
  padding: 40px 0;
  text-align: center;
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.matrix-scroll {
  overflow-x: auto;
}

.matrix {
  display: grid;
  gap: 4px;
  min-width: 560px;
}

.matrix__corner,
.matrix__head,
.matrix__row-label {
  display: flex;
  align-items: center;
  font-size: 13px;
  color: var(--text-muted);
}

.matrix__head {
  justify-content: center;
  padding-bottom: 4px;
  text-align: center;
  line-height: 1.25;
}

.matrix__row-label {
  padding-right: 8px;
  line-height: 1.25;
}

.matrix__head--active,
.matrix__row-label--active {
  color: var(--select-text);
  font-weight: 700;
}

.matrix__head--active {
  background: var(--select-bg);
  border-radius: 4px;
  box-shadow: inset 0 -2px 0 var(--select-border);
}

.matrix__row-label--active {
  padding-left: 6px;
  border-radius: 4px;
  background: var(--select-bg);
  box-shadow: inset 2px 0 0 var(--select-border);
}

.matrix-panel__focus {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 12px;
  margin-bottom: 12px;
  padding: 8px 12px;
  border: 1px solid var(--select-border);
  border-radius: var(--radius-control);
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-ring);
}

.matrix-panel__focus-label {
  font-size: var(--fs-aux);
  color: var(--select-text);
  font-weight: 600;
}

.matrix-panel__focus-names {
  font-size: var(--fs-body);
  font-weight: 700;
  color: var(--text-primary);
}

.matrix-panel__focus-value {
  font-size: var(--fs-body);
  font-weight: 700;
  color: var(--select-text);
}

.matrix-panel__focus-hint {
  font-size: 13px;
  color: var(--text-muted);
}

.matrix__cell {
  display: flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  min-height: 46px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: var(--bg-panel-2);
  color: var(--text-primary);
  font-family: inherit;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.matrix__cell:hover {
  border-color: var(--border-strong);
}

.matrix__cell--diagonal {
  color: var(--text-muted);
  font-weight: 400;
}

/* 选中态：单层 3px 边框，浅色纯黑 / 深色纯白，不加双层描边、阴影或发光 */
.matrix__cell--active {
  border: 3px solid var(--matrix-select-border);
  font-weight: 800;
}

.matrix__cell--active:hover {
  border-color: var(--matrix-select-border);
}

.corr-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 14px;
  font-size: 13px;
  color: var(--text-muted);
}

.corr-legend__scale {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 200px;
}

.corr-legend__bar {
  display: block;
  height: 10px;
  border-radius: 5px;
  background: linear-gradient(
    90deg,
    var(--teal) 0%,
    var(--corr-neg-soft) 32%,
    var(--corr-mid) 50%,
    var(--corr-pos-soft) 68%,
    var(--purple) 100%
  );
}

.corr-legend__ticks {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--text-muted);
}

.corr-legend__note {
  margin-left: 4px;
}

.pair-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
}

.pair-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.pair-item:hover {
  border-color: var(--border-strong);
}

.pair-item--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-ring);
}

.pair-item__names {
  display: flex;
  flex-direction: column;
  gap: 2px;
  text-align: left;
}

.pair-item__name {
  font-size: var(--fs-small);
  color: var(--text-primary);
}

.pair-item__value {
  font-size: var(--fs-h2);
  font-weight: 600;
}

.pair-item__value.is-up {
  color: var(--purple);
}

.pair-item__value.is-down {
  color: var(--teal);
}

.pair-list__empty {
  padding: 16px 0;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.pair-panel__note {
  margin: 14px 0 0;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.rolling__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.rolling__subtitle {
  margin: 4px 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.rolling__empty {
  padding: 30px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.rolling-chart {
  display: block;
  width: 100%;
  height: auto;
}

.rolling-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: 1;
}

.rolling-chart__grid--zero {
  stroke: var(--chart-zero);
  stroke-dasharray: 4 3;
}

.rolling-chart__tick {
  fill: var(--chart-axis);
  font-size: 13px;
}

.rolling-chart__line {
  fill: none;
  stroke: var(--purple);
  stroke-width: 2.2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

@media (max-width: 1180px) {
  .corr__body {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
