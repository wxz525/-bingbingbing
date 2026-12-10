<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type {
  AlertTypeKey,
  LocateStatus,
  MarketAlertRecord,
} from '@/composables/useMarketAlertLink'

const props = withDefaults(
  defineProps<{
    visible: boolean
    records: MarketAlertRecord[]
    loading?: boolean
    error?: string | null
    selectedId: string | null
    locateStatus?: LocateStatus
    locateMessage?: string
    dataDate: string | null
  }>(),
  { loading: false, error: null, locateStatus: 'idle', locateMessage: '' },
)

const emit = defineEmits<{
  (event: 'update:visible', value: boolean): void
  (event: 'select', record: MarketAlertRecord): void
  (event: 'retry'): void
}>()

const activeFilter = ref<'all' | AlertTypeKey>('all')

const TYPE_TAB_LABELS: Record<AlertTypeKey, string> = {
  price: '价格异动',
  volatility: '波动率异常',
  drawdown: '深度回撤',
  state: '状态切换',
}

const TYPE_TAB_ORDER: AlertTypeKey[] = ['price', 'volatility', 'drawdown', 'state']

const typeTabs = computed(() => {
  const present = new Set(props.records.map((record) => record.typeKey))
  const tabs: { key: 'all' | AlertTypeKey; label: string }[] = [
    { key: 'all', label: '全部异动' },
  ]
  for (const key of TYPE_TAB_ORDER) {
    if (present.has(key)) {
      tabs.push({ key, label: TYPE_TAB_LABELS[key] })
    }
  }
  return tabs
})

watch(
  () => props.records.map((record) => record.typeKey),
  () => {
    if (activeFilter.value !== 'all' && !props.records.some((record) => record.typeKey === activeFilter.value)) {
      activeFilter.value = 'all'
    }
  },
)

const filteredRecords = computed(() =>
  activeFilter.value === 'all'
    ? props.records
    : props.records.filter((record) => record.typeKey === activeFilter.value),
)

const selectedRecord = computed(
  () => props.records.find((record) => record.id === props.selectedId) ?? null,
)

const locateBanner = computed(() => {
  if (!selectedRecord.value) {
    return null
  }
  if (props.locateStatus === 'not-found') {
    return `未在「${selectedRecord.value.assetName}」行情中找到 ${selectedRecord.value.triggerDate}，无法定位`
  }
  if (props.locateStatus === 'load-error') {
    return props.locateMessage || `${selectedRecord.value.assetName} 行情加载失败，暂未标记异动位置`
  }
  return null
})

function valueTone(record: MarketAlertRecord): 'up' | 'down' | 'neutral' {
  if (record.typeKey === 'price') {
    return record.triggerValue >= 0 ? 'up' : 'down'
  }
  if (record.typeKey === 'drawdown') {
    return 'down'
  }
  return 'neutral'
}

function handleSelect(record: MarketAlertRecord): void {
  if (record.isMarket) {
    return
  }
  emit('select', record)
}

function close(): void {
  emit('update:visible', false)
}

function handleEscape(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.visible) {
    close()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleEscape)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleEscape)
})
</script>

<template>
  <el-popover
    :visible="visible"
    trigger="click"
    placement="bottom-end"
    :width="400"
    :show-arrow="false"
    popper-class="market-alert-popper"
    @update:visible="(value: boolean) => emit('update:visible', value)"
  >
    <template #reference>
      <slot name="reference" />
    </template>

    <div class="ma-popover" @click.stop>
      <header class="ma-popover__head">
        <span class="ma-popover__bar" aria-hidden="true"></span>
        <span class="ma-popover__title">市场异动</span>
        <span class="ma-popover__count">{{ records.length }}</span>
        <span v-if="dataDate" class="ma-popover__date">数据截至 {{ dataDate }}</span>
        <button type="button" class="ma-popover__close" aria-label="关闭" @click="close">
          ×
        </button>
      </header>

      <div v-if="locateBanner" class="ma-popover__banner">
        {{ locateBanner }}
      </div>

      <div v-if="records.length" class="ma-popover__tabs" role="tablist">
        <button
          v-for="tab in typeTabs"
          :key="tab.key"
          type="button"
          role="tab"
          class="ma-tab"
          :class="{ 'ma-tab--active': activeFilter === tab.key }"
          :aria-selected="activeFilter === tab.key"
          @click="activeFilter = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>

      <div class="ma-popover__body">
        <div v-if="loading && !records.length" class="ma-popover__state">
          <span class="ma-spinner" aria-hidden="true"></span>
          <span>异动数据加载中…</span>
        </div>

        <div v-else-if="error && !records.length" class="ma-popover__state">
          <span class="ma-popover__error-text">{{ error }}</span>
          <button type="button" class="ma-popover__retry" @click="emit('retry')">重试</button>
        </div>

        <ul v-else-if="records.length" class="ma-list">
          <li
            v-for="record in filteredRecords"
            :key="record.id"
            class="ma-list__row"
            :class="{
              'ma-list__row--active': record.id === selectedId,
              'ma-list__row--static': record.isMarket,
            }"
            role="button"
            :tabindex="record.isMarket ? -1 : 0"
            :aria-disabled="record.isMarket ? 'true' : undefined"
            :title="record.isMarket ? '市场级事件没有对应资产，无法定位到行情图' : '点击定位到该资产的行情走势'"
            @click="handleSelect(record)"
            @keydown.enter="handleSelect(record)"
          >
            <span v-if="record.id === selectedId" class="ma-list__marker" aria-hidden="true"></span>
            <div class="ma-list__main">
              <div class="ma-list__line">
                <span class="ma-list__asset">{{ record.assetName }}</span>
                <span class="ma-list__level">{{ record.levelLabel }}</span>
              </div>
              <div class="ma-list__line ma-list__line--muted">
                <span>{{ record.windCode ?? '--' }}</span>
                <span class="ma-list__dot">·</span>
                <span>{{ record.typeLabel }}</span>
              </div>
              <div class="ma-list__line ma-list__line--reason">{{ record.message }}</div>
            </div>
            <div class="ma-list__side">
              <span
                class="ma-list__value"
                :class="`ma-list__value--${valueTone(record)}`"
              >
                {{ record.triggerValueLabel }}
              </span>
              <span class="ma-list__date">{{ record.triggerDate }}</span>
            </div>
          </li>
          <li v-if="!filteredRecords.length" class="ma-popover__state ma-popover__state--inline">
            当前分类暂无异动
          </li>
        </ul>

        <div v-else class="ma-popover__state">当前监测范围内暂无异动</div>
      </div>

      <footer class="ma-popover__foot">
        <span>
          <template v-if="activeFilter === 'all'">共 {{ records.length }} 条异动</template>
          <template v-else>筛选 {{ filteredRecords.length }} / {{ records.length }} 条</template>
        </span>
      </footer>
    </div>
  </el-popover>
</template>

<style scoped>
.ma-popover {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-height: 480px;
  color: var(--ma-text);
  background: var(--ma-bg);
  font-size: 13px;
}

.ma-popover__head {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px 10px 16px;
  background: var(--ma-head-bg);
  border-bottom: 1px solid var(--ma-divider);
}

.ma-popover__bar {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--ma-gold);
}

.ma-popover__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--ma-text);
  letter-spacing: 0.02em;
}

.ma-popover__count {
  padding: 1px 8px;
  background: var(--ma-gold-soft);
  color: var(--ma-gold);
  font-size: 12px;
  font-weight: 600;
  border-radius: 2px;
}

.ma-popover__date {
  margin-left: auto;
  font-size: 12px;
  color: var(--ma-muted);
}

.ma-popover__close {
  width: 20px;
  height: 20px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--ma-muted);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  border-radius: 2px;
}

.ma-popover__close:hover {
  color: var(--ma-text);
  background: var(--ma-close-hover-bg);
}

.ma-popover__banner {
  padding: 7px 12px;
  background: var(--ma-banner-bg);
  border-bottom: 1px solid var(--ma-divider);
  color: var(--ma-error);
  font-size: 12px;
  line-height: 1.5;
}

.ma-popover__tabs {
  display: flex;
  gap: 4px;
  padding: 0 12px;
  background: var(--ma-tabs-bg);
  border-bottom: 1px solid var(--ma-divider);
}

.ma-tab {
  position: relative;
  padding: 9px 12px 8px;
  border: none;
  background: transparent;
  color: var(--ma-muted);
  font-size: 13px;
  cursor: pointer;
}

.ma-tab:hover {
  color: var(--ma-text);
}

.ma-tab--active {
  color: var(--ma-gold);
  font-weight: 600;
}

.ma-tab--active::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  background: var(--ma-gold);
}

.ma-popover__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  background: var(--ma-bg);
}

.ma-popover__body::-webkit-scrollbar {
  width: 6px;
}

.ma-popover__body::-webkit-scrollbar-thumb {
  background: var(--ma-border);
  border-radius: 3px;
}

.ma-popover__state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 16px;
  color: var(--ma-muted);
  font-size: 13px;
}

.ma-popover__state--inline {
  padding: 24px 16px;
}

.ma-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid var(--ma-border);
  border-top-color: var(--ma-gold);
  border-radius: 50%;
  animation: ma-spin 0.8s linear infinite;
}

@keyframes ma-spin {
  to {
    transform: rotate(360deg);
  }
}

.ma-popover__error-text {
  color: var(--ma-error);
}

.ma-popover__retry {
  padding: 4px 14px;
  border: 1px solid var(--ma-border);
  background: var(--ma-head-bg);
  color: var(--ma-text);
  font-size: 12px;
  cursor: pointer;
  border-radius: 2px;
}

.ma-popover__retry:hover {
  border-color: var(--ma-gold);
  color: var(--ma-gold);
}

.ma-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.ma-list__row {
  position: relative;
  display: flex;
  align-items: stretch;
  gap: 10px;
  padding: 10px 12px 10px 12px;
  border-bottom: 1px solid var(--ma-divider);
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.ma-list__row:hover {
  background: var(--ma-hover-bg);
}

.ma-list__row--active {
  background: var(--ma-active-bg);
}

.ma-list__row--static {
  cursor: default;
}

.ma-list__marker {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--ma-gold);
}

.ma-list__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ma-list__line {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.ma-list__line--muted {
  color: var(--ma-muted);
  font-size: 12px;
}

.ma-list__line--reason {
  color: var(--ma-muted-2);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ma-list__asset {
  font-weight: 600;
  color: var(--ma-text);
  font-size: 13px;
}

.ma-list__level {
  font-size: 11px;
  color: var(--ma-gold);
}

.ma-list__dot {
  color: var(--ma-faint);
}

.ma-list__side {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  justify-content: center;
  gap: 3px;
}

.ma-list__value {
  font-size: 14px;
  font-weight: 700;
  line-height: 1.2;
}

.ma-list__value--up {
  color: var(--ma-up);
}

.ma-list__value--down {
  color: var(--ma-down);
}

.ma-list__value--neutral {
  color: var(--ma-gold);
}

.ma-list__date {
  font-size: 11px;
  color: var(--ma-muted-2);
}

.ma-popover__foot {
  padding: 7px 12px;
  background: var(--ma-tabs-bg);
  border-top: 1px solid var(--ma-divider);
  color: var(--ma-muted);
  font-size: 12px;
  text-align: right;
}
</style>

<!-- el-popover 被 teleport 到 body，scoped 样式无法命中，使用非 scoped 块并以前缀类名限定作用域。
     主题变量挂在 popper 容器上，供 scoped 块内 var(--ma-*) 继承使用；深色为默认值，明亮模式在下方覆盖。 -->
<style>
.market-alert-popper.el-popper {
  --ma-bg: #26282b;
  --ma-head-bg: #303236;
  --ma-tabs-bg: #202225;
  --ma-border: #484a4d;
  --ma-divider: #434549;
  --ma-text: #f1f1f1;
  --ma-muted: #aaaaaa;
  --ma-muted-2: #8c8c8c;
  --ma-faint: #5a5c60;
  --ma-gold: #d9b66b;
  --ma-gold-soft: rgba(217, 182, 107, 0.16);
  --ma-hover-bg: #34363a;
  --ma-active-bg: #373329;
  --ma-close-hover-bg: #3a3c40;
  --ma-banner-bg: #3a2a2a;
  --ma-error: #ffb3b3;
  --ma-up: #ff5b5b;
  --ma-down: #2ea043;
  --ma-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);

  background: var(--ma-bg) !important;
  border: 1px solid var(--ma-border) !important;
  border-radius: 0 !important;
  padding: 0 !important;
  box-shadow: var(--ma-shadow) !important;
}

:root[data-theme='white'] .market-alert-popper.el-popper {
  --ma-bg: #f4f5f7;
  --ma-head-bg: #e8eaed;
  --ma-tabs-bg: #f4f5f7;
  --ma-border: #d5d8dd;
  --ma-divider: #dcdde1;
  --ma-text: #24272c;
  --ma-muted: #666a73;
  --ma-muted-2: #8a8e96;
  --ma-faint: #b4b8bf;
  --ma-gold: #96701e;
  --ma-gold-soft: rgba(150, 112, 30, 0.14);
  --ma-hover-bg: #ebedf0;
  --ma-active-bg: #f5ecd6;
  --ma-close-hover-bg: #dcdfe3;
  --ma-banner-bg: #fbe9e9;
  --ma-error: #b02a37;
  --ma-up: #d92f4b;
  --ma-down: #1a7f3a;
  --ma-shadow: 0 6px 20px rgba(0, 0, 0, 0.12);
}

.market-alert-popper .el-popper__arrow {
  display: none !important;
}
</style>
