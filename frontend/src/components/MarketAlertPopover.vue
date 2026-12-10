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

const typeTabs = computed(() => {
  const present = new Set(props.records.map((record) => record.typeKey))
  const tabs: { key: 'all' | AlertTypeKey; label: string }[] = [
    { key: 'all', label: '全部异动' },
  ]
  if (present.has('price')) {
    tabs.push({ key: 'price', label: '价格异动' })
  }
  if (present.has('volatility')) {
    tabs.push({ key: 'volatility', label: '波动率异常' })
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
  return 'neutral'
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
            :class="{ 'ma-list__row--active': record.id === selectedId }"
            @click="emit('select', record)"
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
  color: #f1f1f1;
  background: #26282b;
  font-size: 13px;
}

.ma-popover__head {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px 10px 16px;
  background: #303236;
  border-bottom: 1px solid #434549;
}

.ma-popover__bar {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: #d9b66b;
}

.ma-popover__title {
  font-size: 14px;
  font-weight: 600;
  color: #f1f1f1;
  letter-spacing: 0.02em;
}

.ma-popover__count {
  padding: 1px 8px;
  background: rgba(217, 182, 107, 0.16);
  color: #d9b66b;
  font-size: 12px;
  font-weight: 600;
  border-radius: 2px;
}

.ma-popover__date {
  margin-left: auto;
  font-size: 12px;
  color: #aaaaaa;
}

.ma-popover__close {
  width: 20px;
  height: 20px;
  padding: 0;
  border: none;
  background: transparent;
  color: #aaaaaa;
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  border-radius: 2px;
}

.ma-popover__close:hover {
  color: #f1f1f1;
  background: #3a3c40;
}

.ma-popover__banner {
  padding: 7px 12px;
  background: #3a2a2a;
  border-bottom: 1px solid #434549;
  color: #ffb3b3;
  font-size: 12px;
  line-height: 1.5;
}

.ma-popover__tabs {
  display: flex;
  gap: 4px;
  padding: 0 12px;
  background: #202225;
  border-bottom: 1px solid #434549;
}

.ma-tab {
  position: relative;
  padding: 9px 12px 8px;
  border: none;
  background: transparent;
  color: #aaaaaa;
  font-size: 13px;
  cursor: pointer;
}

.ma-tab:hover {
  color: #f1f1f1;
}

.ma-tab--active {
  color: #d9b66b;
  font-weight: 600;
}

.ma-tab--active::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  background: #d9b66b;
}

.ma-popover__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  background: #26282b;
}

.ma-popover__body::-webkit-scrollbar {
  width: 6px;
}

.ma-popover__body::-webkit-scrollbar-thumb {
  background: #484a4d;
  border-radius: 3px;
}

.ma-popover__state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 16px;
  color: #aaaaaa;
  font-size: 13px;
}

.ma-popover__state--inline {
  padding: 24px 16px;
}

.ma-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid #484a4d;
  border-top-color: #d9b66b;
  border-radius: 50%;
  animation: ma-spin 0.8s linear infinite;
}

@keyframes ma-spin {
  to {
    transform: rotate(360deg);
  }
}

.ma-popover__error-text {
  color: #ffb3b3;
}

.ma-popover__retry {
  padding: 4px 14px;
  border: 1px solid #484a4d;
  background: #303236;
  color: #f1f1f1;
  font-size: 12px;
  cursor: pointer;
  border-radius: 2px;
}

.ma-popover__retry:hover {
  border-color: #d9b66b;
  color: #d9b66b;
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
  border-bottom: 1px solid #434549;
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.ma-list__row:hover {
  background: #34363a;
}

.ma-list__row--active {
  background: #373329;
}

.ma-list__marker {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: #d9b66b;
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
  color: #aaaaaa;
  font-size: 12px;
}

.ma-list__line--reason {
  color: #8c8c8c;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ma-list__asset {
  font-weight: 600;
  color: #f1f1f1;
  font-size: 13px;
}

.ma-list__level {
  font-size: 11px;
  color: #d9b66b;
}

.ma-list__dot {
  color: #5a5c60;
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
  color: #ff5b5b;
}

.ma-list__value--down {
  color: #2ea043;
}

.ma-list__value--neutral {
  color: #d9b66b;
}

.ma-list__date {
  font-size: 11px;
  color: #8c8c8c;
}

.ma-popover__foot {
  padding: 7px 12px;
  background: #202225;
  border-top: 1px solid #434549;
  color: #aaaaaa;
  font-size: 12px;
  text-align: right;
}
</style>

<!-- el-popover 被 teleport 到 body，scoped 样式无法命中，使用非 scoped 块并以前缀类名限定作用域 -->
<style>
.market-alert-popper.el-popper {
  background: #26282b !important;
  border: 1px solid #484a4d !important;
  border-radius: 0 !important;
  padding: 0 !important;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35) !important;
}

.market-alert-popper .el-popper__arrow {
  display: none !important;
}
</style>
