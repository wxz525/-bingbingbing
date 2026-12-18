<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import CorrelationMatrixPanel from '@/components/CorrelationMatrixPanel.vue'
import MultiAssetComparePanel from '@/components/MultiAssetComparePanel.vue'
import RatioSpreadPanel from '@/components/RatioSpreadPanel.vue'
import ScenarioResearchPanel from '@/components/ScenarioResearchPanel.vue'

import { useResearchAssets, type ResearchTab } from '@/composables/useResearchAssets'

type RangeKey = '1m' | '3m' | '1y' | '3y' | 'all'

const RANGE_OPTIONS: { label: string; value: RangeKey; days: number | null }[] = [
  { label: '近1月', value: '1m', days: 31 },
  { label: '近3月', value: '3m', days: 92 },
  { label: '近1年', value: '1y', days: 366 },
  { label: '近3年', value: '3y', days: 1096 },
  { label: '全部', value: 'all', days: null },
]

const props = withDefaults(
  defineProps<{
    visible?: boolean
    /** 从行情看板跳转时带入的指标 key */
    initialKey?: string | null
    /** 从首页信号卡进入时指定的标签 */
    initialTab?: ResearchTab | null
  }>(),
  { visible: true, initialKey: null, initialTab: null },
)

const TABS: { key: ResearchTab; label: string; hint: string }[] = [
  { key: 'correlation', label: '相关性分析', hint: '资产相关性矩阵 · 滚动相关性' },
  { key: 'compare', label: '多资产对比', hint: '标准化走势 · 收益与波动' },
  { key: 'ratios', label: '比值与利差', hint: '商品比值 · 风格比值 · 期限利差' },
  { key: 'scenario', label: '市场情境研究', hint: '滚动收益 × 波动率 · 规则型分类' },
]

const activeTab = ref<ResearchTab>(props.initialTab ?? 'correlation')
const { catalog, selected, search, onlySelected, groups, limit, toggle, refresh, loading, error,
  series, seriesError, busy, yields } = useResearchAssets(activeTab, () => props.visible)
const loadedNames = computed(() => Object.keys(series.value))
const ready = computed(() => !busy.value && !seriesError.value && selected.value.every(name => series.value[name]))
const activeKey = ref(props.initialKey ?? '')
const range = ref<RangeKey>('1y')

const days = computed(() => RANGE_OPTIONS.find((item) => item.value === range.value)?.days ?? null)
const rangeLabel = computed(
  () => RANGE_OPTIONS.find((item) => item.value === range.value)?.label ?? '',
)

watch(
  () => props.initialKey,
  (key) => {
    if (key) {
      activeKey.value = key
      activeTab.value = 'ratios'
    }
  },
)

watch(
  () => props.initialTab,
  (tab) => {
    if (tab) {
      activeTab.value = tab
    }
  },
)
</script>

<template>
  <div class="research">
    <header v-if="activeTab === 'ratios'" class="research__head">
      <div class="research__range" role="group" aria-label="时间区间">
        <button
          v-for="option in RANGE_OPTIONS"
          :key="option.value"
          type="button"
          class="range-button"
          :class="{ 'range-button--active': range === option.value }"
          @click="range = option.value"
        >
          {{ option.label }}
        </button>
      </div>
    </header>

    <nav class="research__tabs section-switch" aria-label="关联研究子栏目">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        class="research-tab"
        :aria-pressed="activeTab === tab.key"
        :class="{ 'research-tab--active': activeTab === tab.key }"
        @click="activeTab = tab.key"
      >
        <span class="research-tab__label">{{ tab.label }}</span>
        <span class="research-tab__hint">{{ tab.hint }}</span>
      </button>
    </nav>

    <aside v-if="activeTab !== 'ratios'" class="asset-picker" aria-label="研究资产">
      <div class="picker-head">
        <strong>研究资产</strong>
        <button type="button" :disabled="loading" @click="refresh()">刷新</button>
      </div>
      <input v-model="search" type="search" placeholder="搜索名称、类别或 Wind 代码" aria-label="搜索研究资产" />
      <div class="picker-head">
        <button type="button" :aria-pressed="onlySelected" @click="onlySelected = !onlySelected">
          {{ onlySelected ? '查看全部' : '只看已选' }} · {{ selected.length }}
        </button>
        <small>{{ activeTab === 'compare' ? '价格类 · 最多 5 个' : activeTab === 'scenario' ? '价格类资产' : '至少 2 个' }}</small>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="loading && !catalog.length">资产加载中…</p>
      <p v-else-if="!groups.length">{{ catalog.length ? '没有匹配的资产' : '暂无可用资产' }}</p>
      <div class="picker-scroll">
        <section v-for="group in groups" :key="group.category">
          <h3>{{ group.category }} · {{ group.items.length }}</h3>
          <button v-for="item in group.items" :key="item.name" type="button" class="picker-asset"
            :aria-pressed="selected.includes(item.name)"
            :disabled="selected.length >= limit && !selected.includes(item.name)"
            @click="toggle(item.name)">
            <span>{{ item.name }}<small v-if="item.wind_code">{{ item.wind_code }}</small></span>
            <span aria-hidden="true">{{ selected.includes(item.name) ? '✓' : '+' }}</span>
          </button>
        </section>
      </div>
    </aside>
    <RatioSpreadPanel v-if="activeTab === 'ratios'" v-model:active-key="activeKey" :days="days" :range-label="rangeLabel" />
    <p v-else-if="!catalog.length && loading" role="status">正在读取资产目录…</p>
    <p v-else-if="selected.length < 2" role="status">请在研究资产中选择至少两个标的。</p>
    <MultiAssetComparePanel v-else-if="activeTab === 'compare'" :assets="selected" />
    <div v-else>
      <p v-if="seriesError" role="alert">{{ seriesError }} <button type="button" @click="refresh()">重试</button></p>
      <p v-else-if="busy" role="status">正在加载所选资产行情…</p>
      <template v-if="loadedNames.length">
        <CorrelationMatrixPanel v-if="activeTab === 'correlation'" v-show="ready" :assets="loadedNames" :series="series" :yields="yields" />
        <ScenarioResearchPanel v-else v-show="ready" :assets="loadedNames" :series="series" />
      </template>
    </div>
  </div>
</template>

<style scoped>
.research {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.research__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.research__title {
  margin: 6px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.research__subtitle {
  margin: 8px 0 0;
  max-width: 620px;
  font-size: var(--fs-body);
  color: var(--text-secondary);
}

.research__range {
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
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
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

.research__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}

.research-tab {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.research-tab:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.research-tab--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-ring);
}

.research-tab__label {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text-primary);
}

.research-tab--active .research-tab__label {
  color: var(--select-text);
}

.research-tab__hint {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
</style>
