<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import CorrelationMatrixPanel from '@/components/CorrelationMatrixPanel.vue'
import MultiAssetComparePanel from '@/components/MultiAssetComparePanel.vue'
import RatioSpreadPanel from '@/components/RatioSpreadPanel.vue'

type RangeKey = '1m' | '3m' | '1y' | '3y' | 'all'
type ResearchTab = 'correlation' | 'compare' | 'ratios' | 'scenario'

const RANGE_OPTIONS: { label: string; value: RangeKey; days: number | null }[] = [
  { label: '近1月', value: '1m', days: 31 },
  { label: '近3月', value: '3m', days: 92 },
  { label: '近1年', value: '1y', days: 366 },
  { label: '近3年', value: '3y', days: 1096 },
  { label: '全部', value: 'all', days: null },
]

const props = withDefaults(
  defineProps<{
    /** 从行情看板跳转时带入的指标 key */
    initialKey?: string | null
    /** 从首页信号卡进入时指定的标签 */
    initialTab?: ResearchTab | null
  }>(),
  { initialKey: null, initialTab: null },
)

const TABS: { key: ResearchTab; label: string; hint: string }[] = [
  { key: 'correlation', label: '相关性分析', hint: '资产相关性矩阵 · 滚动相关性' },
  { key: 'compare', label: '多资产对比', hint: '标准化走势 · 收益与波动' },
  { key: 'ratios', label: '比值与利差', hint: '商品比值 · 风格比值 · 期限利差' },
  { key: 'scenario', label: '市场情境研究', hint: '依赖市场状态标签' },
]

const activeTab = ref<ResearchTab>(props.initialTab ?? 'correlation')
const activeKey = ref(props.initialKey ?? 'gold_silver')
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
    <header class="research__head">
      <div>
        <p class="eyebrow">Asset Relationships</p>
        <h1 class="research__title">关联研究</h1>
        <p class="research__subtitle">
          用统一的历史样本口径比较资产之间的相对强弱、相关性与利差结构。
        </p>
      </div>
      <div v-if="activeTab === 'ratios'" class="research__range" role="group" aria-label="时间区间">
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

    <nav class="research__tabs" aria-label="关联研究子栏目">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        class="research-tab"
        :class="{ 'research-tab--active': activeTab === tab.key }"
        @click="activeTab = tab.key"
      >
        <span class="research-tab__label">{{ tab.label }}</span>
        <span class="research-tab__hint">{{ tab.hint }}</span>
      </button>
    </nav>

    <div v-show="activeTab === 'correlation'">
      <CorrelationMatrixPanel />
    </div>

    <div v-show="activeTab === 'compare'">
      <MultiAssetComparePanel />
    </div>

    <div v-show="activeTab === 'ratios'">
      <RatioSpreadPanel v-model:active-key="activeKey" :days="days" :range-label="rangeLabel" />
    </div>

    <section v-if="activeTab === 'scenario'" class="scenario">
      <p class="eyebrow">Market Scenario</p>
      <h2 class="scenario__title">市场情境研究尚未接入</h2>
      <p class="scenario__text">
        该功能需要真实的市场状态标签（例如上涨、下跌、震荡、高波动等），用于统计不同状态下各资产的表现与相关性变化。
        当前系统尚未接入市场状态模型，因此本页不提供任何情境统计结果，也不会以固定阈值虚构状态划分。
      </p>
      <ul class="scenario__list">
        <li>已具备：历史行情、资产相关性矩阵、滚动相关性、比值与利差。</li>
        <li>接入市场状态模型后，可在本页展示各状态下的资产收益分布与相关性变化。</li>
        <li>在此之前，可在「市场监控 → 风险监测」查看基于历史行情的波动率与回撤特征。</li>
      </ul>
    </section>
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
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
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
  border-color: var(--accent);
  background: var(--accent-soft);
}

.research-tab__label {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text-primary);
}

.research-tab--active .research-tab__label {
  color: var(--accent);
}

.research-tab__hint {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.scenario {
  padding: 26px 28px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.scenario__title {
  margin: 6px 0 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.scenario__text {
  margin: 12px 0 0;
  max-width: 760px;
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--text-secondary);
}

.scenario__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 16px 0 0;
  padding-left: 20px;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-muted);
}
</style>
