<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { getMarketCompare } from '@/api/market'
import MarketCompareChart from '@/components/MarketCompareChart.vue'
import type { MarketCompareResponse } from '@/types/market'
import { isAbortError } from '@/utils/format'

type RangeKey = '1m' | '3m' | '1y' | '3y'

const RANGES: { key: RangeKey; label: string; days: number }[] = [
  { key: '1m', label: '近 1 月', days: 31 },
  { key: '3m', label: '近 3 月', days: 92 },
  { key: '1y', label: '近 1 年', days: 366 },
  { key: '3y', label: '近 3 年', days: 1096 },
]

const CANDIDATES = [
  '沪深300',
  '中证500',
  '创业板指',
  '恒生指数',
  '标普500',
  '纳斯达克100',
  'COMEX黄金期货',
  'WTI原油',
  '美元指数DXY',
  '比特币BTC',
]

const MAX_SELECTION = 5

const selected = ref<string[]>(['沪深300', '标普500', 'COMEX黄金期货', '美元指数DXY'])
const range = ref<RangeKey>('1y')
const data = ref<MarketCompareResponse | null>(null)
const loading = ref(false)
const errorMessage = ref('')

let controller: AbortController | null = null

const days = computed(() => RANGES.find((item) => item.key === range.value)?.days ?? 366)

function toggle(name: string): void {
  if (selected.value.includes(name)) {
    if (selected.value.length <= 2) {
      return
    }
    selected.value = selected.value.filter((item) => item !== name)
    return
  }
  if (selected.value.length >= MAX_SELECTION) {
    return
  }
  selected.value = [...selected.value, name]
}

async function load(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  loading.value = true
  errorMessage.value = ''
  try {
    data.value = await getMarketCompare(selected.value, days.value, signal)
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    data.value = null
    errorMessage.value = error instanceof Error ? error.message : '多资产对比加载失败'
  } finally {
    if (!signal.aborted) {
      loading.value = false
    }
  }
}

watch([selected, range], load, { immediate: true, deep: true })

onBeforeUnmount(() => {
  controller?.abort()
})

function annualizedVolatility(values: (number | null)[]): number | null {
  const returns: number[] = []
  for (let index = 1; index < values.length; index += 1) {
    const previous = values[index - 1]
    const current = values[index]
    if (previous === null || current === null || previous === 0) {
      continue
    }
    returns.push(current / previous - 1)
  }
  if (returns.length < 20) {
    return null
  }
  const mean = returns.reduce((sum, item) => sum + item, 0) / returns.length
  const variance =
    returns.reduce((sum, item) => sum + (item - mean) ** 2, 0) / (returns.length - 1)
  return Math.sqrt(variance) * Math.sqrt(252)
}

const stats = computed(() => {
  const response = data.value
  if (!response) {
    return []
  }
  return response.items.map((item) => ({
    name: item.name,
    returnText: `${item.total_return >= 0 ? '+' : ''}${(item.total_return * 100).toFixed(2)}%`,
    positive: item.total_return >= 0,
    volatilityText:
      annualizedVolatility(item.values) === null
        ? '--'
        : `${((annualizedVolatility(item.values) as number) * 100).toFixed(1)}%`,
  }))
})
</script>

<template>
  <div class="multi">
    <div class="multi__toolbar">
      <div>
        <span class="multi__label">对比资产（最多 {{ MAX_SELECTION }} 个）</span>
        <div class="multi__chips">
          <button
            v-for="name in CANDIDATES"
            :key="name"
            type="button"
            class="asset-chip"
            :class="{ 'asset-chip--active': selected.includes(name) }"
            @click="toggle(name)"
          >
            {{ name }}
          </button>
        </div>
      </div>
      <div class="multi__range">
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

    <div v-if="errorMessage" class="multi__error">
      <p>{{ errorMessage }}</p>
      <button type="button" class="link-button" @click="load">重新加载</button>
    </div>

    <section v-loading="loading" class="multi__chart">
      <MarketCompareChart
        v-if="data && data.items.length"
        :dates="data.dates"
        :items="data.items"
      />
      <p v-else-if="!loading && !errorMessage" class="multi__empty">
        选择至少 2 个资产开始对比
      </p>
    </section>

    <section v-if="stats.length" class="multi__stats">
      <div class="multi__stats-head">
        <h3 class="multi__stats-title">区间收益与波动</h3>
        <span class="data-hint">统一换算到共同起点 = 100，年化波动率按 252 个交易日</span>
      </div>
      <div class="multi-table">
        <div class="multi-table__row multi-table__row--head">
          <span>资产</span>
          <span>区间涨跌</span>
          <span>年化波动率</span>
        </div>
        <div v-for="row in stats" :key="row.name" class="multi-table__row">
          <span class="multi-table__name">{{ row.name }}</span>
          <span class="multi-table__value" :class="row.positive ? 'is-up' : 'is-down'">
            {{ row.returnText }}
          </span>
          <span class="multi-table__value">{{ row.volatilityText }}</span>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.multi {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.multi__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.multi__label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.multi__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
}

.asset-chip {
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}

.asset-chip:hover {
  border-color: var(--hover-border);
  color: var(--hover-text);
  background: var(--hover-bg);
}

.asset-chip--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.multi__range {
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

.multi__error {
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

.multi__error p {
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

.multi__chart {
  min-height: 300px;
  padding: 18px 20px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.multi__empty {
  margin: 0;
  padding: 60px 0;
  text-align: center;
  color: var(--text-muted);
  font-size: var(--fs-small);
}

.multi__stats {
  padding: 20px 22px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.multi__stats-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.multi__stats-title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.multi-table__row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
  color: var(--text-primary);
}

.multi-table__row:last-child {
  border-bottom: 0;
}

.multi-table__row--head {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.multi-table__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.multi-table__value {
  font-weight: 600;
  text-align: right;
}

.multi-table__row--head .multi-table__value,
.multi-table__row--head span:not(:first-child) {
  text-align: right;
  font-weight: 400;
}

.multi-table__value:not(.is-up):not(.is-down) {
  color: var(--text-primary);
}

@media (max-width: 760px) {
  .multi-table__row {
    grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  }

  .multi-table__row span:nth-child(3) {
    display: none;
  }
}
</style>
