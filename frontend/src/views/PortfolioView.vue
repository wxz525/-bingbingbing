<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { listMarketAssets } from '@/api/market'
import type { MarketAsset } from '@/types/market'
import { isAbortError } from '@/utils/format'

const emit = defineEmits<{
  (event: 'open-section', section: 'monitor' | 'research'): void
}>()

const assets = ref<MarketAsset[]>([])
const loading = ref(true)
const errorMessage = ref('')

let controller: AbortController | null = null

async function load(): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await listMarketAssets(controller.signal)
    assets.value = response.items
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    errorMessage.value = error instanceof Error ? error.message : '资产清单加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

onBeforeUnmount(() => {
  controller?.abort()
})

const groups = computed(() => {
  const map = new Map<string, MarketAsset[]>()
  for (const asset of assets.value) {
    const list = map.get(asset.category) ?? []
    list.push(asset)
    map.set(asset.category, list)
  }
  return [...map.entries()].map(([category, items]) => ({
    category,
    items: [...items].sort((a, b) => (a.name < b.name ? -1 : 1)),
  }))
})

const priceAssets = computed(() => assets.value.filter((item) => item.field === 'close').length)
const yieldAssets = computed(() => assets.value.filter((item) => item.field === 'yield').length)
</script>

<template>
  <div class="portfolio">
    <header class="portfolio__head">
      <div>
        <p class="eyebrow">Portfolio Analysis</p>
        <h1 class="portfolio__title">投资组合</h1>
        <p class="portfolio__subtitle">
          以跨资产组合研究为目标的分析工具，不提供真实交易、下单或自动买卖服务。
        </p>
      </div>
      <span class="portfolio__badge">模型尚未接入</span>
    </header>

    <section class="pending">
      <h2 class="pending__title">组合分析模型尚未接入</h2>
      <p class="pending__text">
        组合权重配置、历史回测、风险收益散点图与有效前沿需要统一的收益序列口径、再平衡规则与风险模型。
        当前后端尚未提供组合计算接口，因此本页不提供任何模拟收益、夏普比率或最优组合权重，
        也不会用随机数据填充图表。
      </p>
      <div class="pending__grid">
        <div class="pending__item">
          <span class="pending__label">已具备</span>
          <span class="pending__value">真实资产历史行情、区间收益与滚动波动率</span>
        </div>
        <div class="pending__item">
          <span class="pending__label">缺少</span>
          <span class="pending__value">组合计算接口、再平衡与交易成本假设</span>
        </div>
        <div class="pending__item">
          <span class="pending__label">当前可做</span>
          <span class="pending__value">在关联研究中比较多资产表现与相关性</span>
        </div>
      </div>
      <div class="pending__actions">
        <button type="button" class="ghost-button" @click="emit('open-section', 'research')">
          前往关联研究 →
        </button>
        <button type="button" class="ghost-button" @click="emit('open-section', 'monitor')">
          查看资产详情 →
        </button>
      </div>
    </section>

    <section class="coverage">
      <div class="coverage__head">
        <div>
          <p class="eyebrow">Data Coverage</p>
          <h2 class="coverage__title">可参与研究的资产范围</h2>
          <p class="coverage__note">
            以下为本地行情库当前包含的资产与数据区间。国债收益率仅作利率序列使用，不能直接作为债券投资收益。
          </p>
        </div>
        <div class="coverage__stats">
          <span><b>{{ assets.length }}</b> 项资产</span>
          <span><b>{{ priceAssets }}</b> 条价格序列</span>
          <span><b>{{ yieldAssets }}</b> 条收益率序列</span>
        </div>
      </div>

      <div v-if="errorMessage" class="coverage__error">
        <p>{{ errorMessage }}</p>
        <button type="button" class="ghost-button" @click="load">重新加载</button>
      </div>

      <div v-else-if="loading" class="coverage__loading">资产清单加载中</div>

      <div v-else class="coverage__groups">
        <div v-for="group in groups" :key="group.category" class="coverage-group">
          <h3 class="coverage-group__title">
            {{ group.category }}
            <span class="coverage-group__count">{{ group.items.length }}</span>
          </h3>
          <ul class="coverage-list">
            <li v-for="asset in group.items" :key="asset.name" class="coverage-list__row">
              <span class="coverage-list__name">{{ asset.name }}</span>
              <span class="coverage-list__range">{{ asset.start_date }} ~ {{ asset.end_date }}</span>
              <span class="coverage-list__count">{{ asset.row_count }} 条</span>
            </li>
          </ul>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.portfolio {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.portfolio__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.portfolio__title {
  margin: 6px 0 0;
  font-size: var(--fs-page-title);
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.portfolio__subtitle {
  margin: 8px 0 0;
  max-width: 680px;
  font-size: var(--fs-body);
  color: var(--text-secondary);
}

.portfolio__badge {
  padding: 6px 14px;
  border: 1px solid var(--gold);
  border-radius: 999px;
  color: var(--gold);
  font-size: var(--fs-aux);
  font-weight: 600;
}

.pending {
  padding: 28px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.pending__title {
  margin: 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.pending__text {
  margin: 12px 0 0;
  max-width: 820px;
  font-size: var(--fs-body);
  line-height: 1.75;
  color: var(--text-secondary);
}

.pending__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin-top: 22px;
}

.pending__item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel-2);
}

.pending__label {
  font-size: var(--fs-aux);
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--text-muted);
}

.pending__value {
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-primary);
}

.pending__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 22px;
}

.ghost-button {
  padding: 9px 16px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: var(--fs-small);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.ghost-button:hover {
  border-color: var(--accent);
  background: var(--bg-hover);
}

.coverage {
  padding: 24px 26px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel);
}

.coverage__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.coverage__title {
  margin: 6px 0 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.coverage__note {
  margin: 8px 0 0;
  max-width: 640px;
  font-size: var(--fs-small);
  line-height: 1.6;
  color: var(--text-muted);
}

.coverage__stats {
  display: flex;
  gap: 18px;
  font-size: var(--fs-small);
  color: var(--text-secondary);
}

.coverage__stats b {
  margin-right: 4px;
  font-size: var(--fs-h2);
  color: var(--text-primary);
}

.coverage__loading,
.coverage__error {
  margin-top: 18px;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.coverage__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  border: 1px solid var(--up);
  border-radius: var(--radius-control);
  background: var(--up-soft);
  color: var(--text-primary);
}

.coverage__error p {
  margin: 0;
}

.coverage__groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 22px;
  margin-top: 22px;
}

.coverage-group__title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.coverage-group__count {
  font-size: var(--fs-aux);
  font-weight: 400;
  color: var(--text-muted);
}

.coverage-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.coverage-list__row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) auto;
  gap: 10px;
  padding: 6px 0;
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.coverage-list__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-primary);
}

.coverage-list__range,
.coverage-list__count {
  color: var(--text-muted);
  text-align: right;
}

@media (max-width: 1180px) {
  .pending__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
