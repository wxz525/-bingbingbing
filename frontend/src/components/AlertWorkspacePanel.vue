<script setup lang="ts">
import { computed, ref } from 'vue'

import { useAlertWorkspace } from '@/composables/useAlertWorkspace'
import type { LocateStatus } from '@/composables/useMarketAlertLink'
import { quickTradingRange, type WorkspaceAlert } from '@/utils/alertWorkspace'

const props = withDefaults(
  defineProps<{
    selectedId?: string | null
    locateStatus?: LocateStatus
    locateMessage?: string
  }>(),
  { selectedId: null, locateStatus: 'idle', locateMessage: '' },
)

const emit = defineEmits<{
  (event: 'locate', alert: WorkspaceAlert): void
}>()

const {
  QUICK_DAYS,
  mode,
  day,
  rangeStart,
  rangeEnd,
  rangeValue,
  level,
  asset,
  range,
  items,
  summary,
  filteredTotal,
  total,
  loading,
  loadingMore,
  error,
  records,
  highlights,
  boundText,
  scopeText,
  dataDateText,
  disabledDate,
  load,
  loadMore,
  applyQuick,
  onModeChange,
  resetFilters,
} = useAlertWorkspace()

const expandedIds = ref<string[]>([])

const selectedRecord = computed(
  () => records.value.find((record) => record.id === props.selectedId) ?? null,
)

const locateBanner = computed(() => {
  if (!selectedRecord.value) {
    return null
  }
  if (props.locateStatus === 'not-found') {
    return `未在「${selectedRecord.value.assetLabel}」行情中找到 ${selectedRecord.value.date}，无法在图表中定位`
  }
  if (props.locateStatus === 'load-error') {
    return props.locateMessage || `${selectedRecord.value.assetLabel} 行情加载失败，暂未标记事件位置`
  }
  return null
})

function isExpanded(id: string): boolean {
  return expandedIds.value.includes(id)
}

function toggleDetail(id: string): void {
  expandedIds.value = isExpanded(id)
    ? expandedIds.value.filter((item) => item !== id)
    : [...expandedIds.value, id]
}

function locate(record: WorkspaceAlert): void {
  if (record.isMarket) {
    return
  }
  emit('locate', record)
}

function isActive(record: WorkspaceAlert): boolean {
  return record.id === props.selectedId
}
</script>

<template>
  <section id="alert-workspace" class="aw" aria-label="预警与风险">
    <header class="aw__head">
      <div class="aw__title-block">
        <h2 class="aw__title">预警与风险</h2>
        <p class="aw__hint">
          {{ scopeText }} · 数据日期 {{ dataDateText }} · 统计与列表均来自服务端落库预警
        </p>
      </div>
      <div class="aw__strip" role="group" aria-label="预警概况">
        <span class="aw-strip__item">事件总数 <b>{{ filteredTotal }}</b></span>
        <span class="aw-strip__item">高风险 <b class="is-high">{{ summary?.high ?? 0 }}</b></span>
        <span class="aw-strip__item">提示 <b class="is-warning">{{ summary?.warning ?? 0 }}</b></span>
        <span class="aw-strip__item">受影响资产 <b>{{ summary?.assets ?? 0 }}</b></span>
        <span class="aw-strip__hint">全库 {{ total }} 条</span>
      </div>
    </header>

    <div class="aw__stats" role="group" aria-label="预警统计明细">
      <div class="aw-stat">
        <span class="aw-stat__label">事件总数</span>
        <span class="aw-stat__value">{{ filteredTotal }}</span>
        <span class="aw-stat__hint">全库 {{ total }} 条</span>
      </div>
      <div class="aw-stat">
        <span class="aw-stat__label">高风险</span>
        <span class="aw-stat__value aw-stat__value--high">{{ summary?.high ?? 0 }}</span>
        <span class="aw-stat__hint">{{ mode === 'range' ? '区间累计' : '当日' }}</span>
      </div>
      <div class="aw-stat">
        <span class="aw-stat__label">提示</span>
        <span class="aw-stat__value aw-stat__value--warning">{{ summary?.warning ?? 0 }}</span>
        <span class="aw-stat__hint">{{ mode === 'range' ? '区间累计' : '当日' }}</span>
      </div>
      <div class="aw-stat">
        <span class="aw-stat__label">受影响资产</span>
        <span class="aw-stat__value">{{ summary?.assets ?? 0 }}</span>
        <span class="aw-stat__hint">不含市场整体</span>
      </div>
      <div class="aw-stat">
        <span class="aw-stat__label">交易日数</span>
        <span class="aw-stat__value">{{ summary?.days ?? 0 }}</span>
        <span class="aw-stat__hint">{{ mode === 'range' ? '有事件的天数' : '单日' }}</span>
      </div>
      <template v-if="summary">
        <div class="aw-stat">
          <span class="aw-stat__label">主要风险类型</span>
          <span class="aw-stat__value aw-stat__value--small">{{ highlights.topRule?.label ?? '--' }}</span>
          <span class="aw-stat__hint">{{ highlights.topRule ? `${highlights.topRule.count} 条` : '暂无' }}</span>
        </div>
        <div class="aw-stat">
          <span class="aw-stat__label">主要资产</span>
          <span class="aw-stat__value aw-stat__value--small">{{ highlights.topAsset?.asset ?? '--' }}</span>
          <span class="aw-stat__hint">{{ highlights.topAsset ? `${highlights.topAsset.count} 条` : '暂无' }}</span>
        </div>
      </template>
      <template v-if="mode === 'range' && summary">
        <div class="aw-stat">
          <span class="aw-stat__label">日均事件</span>
          <span class="aw-stat__value">{{ highlights.average === null ? '--' : highlights.average.toFixed(1) }}</span>
          <span class="aw-stat__hint">条 / 交易日</span>
        </div>
        <div class="aw-stat">
          <span class="aw-stat__label">最高风险日</span>
          <span class="aw-stat__value aw-stat__value--small">{{ summary.peak_date ?? '--' }}</span>
          <span class="aw-stat__hint">{{ summary.peak_count }} 条</span>
        </div>
        <div class="aw-stat">
          <span class="aw-stat__label">较前一等长区间</span>
          <span class="aw-stat__value aw-stat__value--small">
            <template v-if="highlights.previousDelta === null">基准不足</template>
            <template v-else>
              {{ highlights.previousDelta >= 0 ? '+' : '' }}{{ highlights.previousDelta }} 条
            </template>
          </span>
          <span class="aw-stat__hint">
            <template v-if="highlights.previousDeltaPct === null">
              {{ summary.previous_total === null ? '无可比区间' : `上期 ${summary.previous_total} 条` }}
            </template>
            <template v-else>
              上期 {{ summary.previous_total }} 条 · {{ highlights.previousDeltaPct >= 0 ? '+' : '' }}{{ highlights.previousDeltaPct.toFixed(0) }}%
            </template>
          </span>
        </div>
      </template>
    </div>

    <div class="aw__body">
      <div class="aw__filters">
        <div class="aw-field">
          <span class="aw-field__label">日期模式</span>
          <el-radio-group :model-value="mode" size="small" @change="onModeChange">
            <el-radio-button value="day">单日</el-radio-button>
            <el-radio-button value="range">区间</el-radio-button>
          </el-radio-group>
        </div>

        <label class="aw-field">
          <span class="aw-field__label">{{ mode === 'day' ? '查看日期' : '起止日期' }}</span>
          <el-date-picker
            v-if="mode === 'day'"
            v-model="day"
            type="date"
            size="small"
            value-format="YYYY-MM-DD"
            :clearable="false"
            :disabled-date="disabledDate"
            aria-label="查看日期"
          />
          <el-date-picker
            v-else
            v-model="rangeValue"
            type="daterange"
            size="small"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            :clearable="false"
            :disabled-date="disabledDate"
            aria-label="区间起止日期"
          />
        </label>

        <div class="aw-field">
          <span class="aw-field__label">快捷回顾（交易日）</span>
          <div class="aw__quick">
            <button
              v-for="days in QUICK_DAYS"
              :key="days"
              type="button"
              class="aw-chip"
              :class="{
                'aw-chip--active':
                  mode === 'range' &&
                  quickTradingRange(range?.trading_dates ?? [], days)?.from === rangeStart &&
                  quickTradingRange(range?.trading_dates ?? [], days)?.to === rangeEnd,
              }"
              @click="applyQuick(days)"
            >
              近 {{ days }}
            </button>
          </div>
        </div>

        <label class="aw-field">
          <span class="aw-field__label">风险级别</span>
          <el-select
            v-model="level"
            size="small"
            clearable
            placeholder="全部级别"
            class="aw-field__select"
            aria-label="风险级别筛选"
          >
            <el-option label="高风险" value="high" />
            <el-option label="提示" value="warning" />
          </el-select>
        </label>

        <label class="aw-field">
          <span class="aw-field__label">资产</span>
          <el-select
            v-model="asset"
            size="small"
            clearable
            filterable
            placeholder="全部资产"
            class="aw-field__select"
            aria-label="资产筛选"
          >
            <el-option v-for="name in range?.assets ?? []" :key="name" :label="name" :value="name" />
          </el-select>
        </label>

        <button type="button" class="aw__reset" @click="resetFilters">清除筛选</button>
      </div>

      <p class="aw__bounds">
        {{ boundText }} · 快捷回顾按「有数据的交易日」计数，区间跨度上限 1830 天
      </p>

      <div v-if="locateBanner" class="aw__banner">{{ locateBanner }}</div>

      <div v-if="error" class="aw__state aw__state--error">
        <span>{{ error }}</span>
        <button type="button" class="aw__link" @click="load">重试</button>
      </div>

      <div v-else-if="loading && !items.length" class="aw__state">预警数据加载中…</div>

      <div v-else-if="!records.length" class="aw__state">
        当前范围没有触发预警；可切换日期或清除筛选后再查看。
      </div>

      <ul v-else class="aw-list" :class="{ 'aw-list--loading': loading }">
        <li v-for="record in records" :key="record.id" class="aw-item">
          <div class="aw-item__head" :class="{ 'aw-item__head--active': isActive(record) }">
            <button
              type="button"
              class="aw-item__main"
              :class="{ 'aw-item__main--static': record.isMarket }"
              :disabled="record.isMarket"
              :title="record.isMarket ? '市场级事件没有对应资产，无法定位到行情图' : '点击定位到该资产的行情走势'"
              @click="locate(record)"
            >
              <span class="aw-item__level" :class="`aw-item__level--${record.level}`">
                {{ record.levelLabel }}
              </span>
              <span class="aw-item__asset">{{ record.assetLabel }}</span>
              <span class="aw-item__rule">{{ record.ruleLabel }}</span>
              <span class="aw-item__date">{{ record.date }}</span>
              <span class="aw-item__value">
                <template v-if="record.valueLabel">{{ record.valueLabel }}</template>
                <template v-else>--</template>
                <template v-if="record.thresholdLabel"> / 阈值 {{ record.thresholdLabel }}</template>
              </span>
              <span class="aw-item__message">{{ record.message }}</span>
            </button>
            <button
              type="button"
              class="aw-item__toggle"
              :aria-expanded="isExpanded(record.id)"
              @click="toggleDetail(record.id)"
            >
              {{ isExpanded(record.id) ? '收起' : '依据' }}
            </button>
          </div>
          <dl v-if="isExpanded(record.id)" class="aw-item__detail">
            <div><dt>规则</dt><dd>{{ record.rule }}（{{ record.ruleLabel }}）</dd></div>
            <div><dt>触发值</dt><dd>{{ record.valueLabel ?? '该规则无数值' }}</dd></div>
            <div><dt>阈值</dt><dd>{{ record.thresholdLabel ?? '--' }}</dd></div>
            <div><dt>落库时间</dt><dd>{{ record.createdAt }}</dd></div>
            <div><dt>事件 ID</dt><dd>{{ record.id }}</dd></div>
            <div v-if="record.taskId !== null"><dt>回放任务</dt><dd>#{{ record.taskId }}</dd></div>
          </dl>
        </li>
      </ul>

      <footer class="aw__foot">
        <span>已显示 {{ items.length }} / {{ filteredTotal }} 条</span>
        <button
          v-if="items.length < filteredTotal"
          type="button"
          class="aw__link"
          :disabled="loadingMore"
          @click="loadMore"
        >
          {{ loadingMore ? '加载中…' : `加载更多（剩余 ${filteredTotal - items.length} 条）` }}
        </button>
      </footer>
    </div>
  </section>
</template>

<style scoped>
.aw {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px 20px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
  scroll-margin-top: 16px;
}

.aw__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 20px;
}

.aw__title-block {
  flex: 0 0 auto;
}

.aw__title {
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
}

.aw__hint {
  margin: 4px 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.aw__strip {
  display: flex;
  flex: 1;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.aw-strip__item b {
  margin-left: 4px;
  font-size: 15px;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.aw-strip__item b.is-high {
  color: var(--up);
}

.aw-strip__item b.is-warning {
  color: var(--gold);
}

.aw-strip__hint {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-faint);
}

.aw__stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 10px;
}

.aw-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-panel);
}

.aw-stat__label {
  font-size: 13px;
  color: var(--text-muted);
}

.aw-stat__value {
  font-size: 20px;
  font-weight: 700;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.aw-stat__value--small {
  font-size: 15px;
  font-weight: 600;
}

.aw-stat__value--high {
  color: var(--up);
}

.aw-stat__value--warning {
  color: var(--gold);
}

.aw-stat__hint {
  font-size: 12px;
  color: var(--text-faint);
}

.aw__body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}

.aw__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
}

.aw-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.aw-field__label {
  font-size: 12px;
  color: var(--text-muted);
}

.aw-field__select {
  width: 150px;
}

.aw__quick {
  display: flex;
  gap: 6px;
}

.aw-chip {
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-panel);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 13px;
  cursor: pointer;
}

.aw-chip:hover {
  border-color: var(--border-strong);
  color: var(--text-primary);
}

.aw-chip--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  color: var(--select-text);
  font-weight: 600;
}

.aw__reset {
  padding: 6px 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.aw__reset:hover {
  text-decoration: underline;
}

.aw__bounds {
  margin: 0;
  font-size: 12px;
  color: var(--text-faint);
}

.aw__banner {
  padding: 8px 12px;
  border: 1px solid var(--orange);
  border-radius: var(--radius-control);
  background: var(--orange-soft);
  color: var(--orange);
  font-size: var(--fs-aux);
}

.aw__state {
  padding: 22px 0;
  text-align: center;
  font-size: var(--fs-small);
  color: var(--text-muted);
}

.aw__state--error {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--up);
}

.aw__link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: var(--fs-aux);
  cursor: pointer;
}

.aw__link:hover {
  text-decoration: underline;
}

.aw__link:disabled {
  color: var(--text-faint);
  cursor: default;
  text-decoration: none;
}

.aw-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 420px;
  margin: 0;
  padding: 0 2px 0 0;
  overflow-y: auto;
  list-style: none;
  transition: opacity 0.15s ease;
}

.aw-list--loading {
  opacity: 0.55;
}

.aw-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.aw-item__head {
  display: flex;
  align-items: stretch;
  gap: 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel);
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.aw-item__head:hover {
  border-color: var(--border-strong);
}

.aw-item__head--active {
  border-color: var(--select-border);
  background: var(--select-bg);
}

.aw-item__main {
  display: grid;
  grid-template-columns: 64px 96px minmax(88px, 110px) 96px minmax(120px, 160px) minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 0;
  padding: 10px 12px;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.aw-item__main--static {
  cursor: default;
}

.aw-item__level {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  text-align: center;
  white-space: nowrap;
}

.aw-item__level--high {
  background: var(--up-soft);
  color: var(--up);
}

.aw-item__level--warning {
  background: var(--gold-soft);
  color: var(--gold);
}

.aw-item__asset {
  font-size: var(--fs-small);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aw-item__rule {
  font-size: 13px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.aw-item__date,
.aw-item__value {
  font-size: 13px;
  color: var(--text-muted);
  white-space: nowrap;
}

.aw-item__message {
  font-size: 13px;
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aw-item__toggle {
  flex: 0 0 auto;
  padding: 0 12px;
  border: 0;
  border-left: 1px solid var(--border);
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
}

.aw-item__toggle:hover {
  background: var(--bg-hover);
}

.aw-item__detail {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 4px 16px;
  margin: 0;
  padding: 10px 14px;
  border-left: 2px solid var(--select-border);
  background: var(--bg-panel);
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.aw-item__detail div {
  display: flex;
  gap: 6px;
  font-size: 12px;
  color: var(--text-muted);
}

.aw-item__detail dt {
  color: var(--text-faint);
}

.aw-item__detail dd {
  margin: 0;
  color: var(--text-secondary);
  word-break: break-all;
}

.aw__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-muted);
}

@media (max-width: 1180px) {
  .aw-item__main {
    grid-template-columns: 64px 96px minmax(0, 1fr) 96px;
    grid-template-areas:
      'level asset rule date'
      'value value message message';
    row-gap: 4px;
  }

  .aw-item__level {
    grid-area: level;
  }

  .aw-item__asset {
    grid-area: asset;
  }

  .aw-item__rule {
    grid-area: rule;
  }

  .aw-item__date {
    grid-area: date;
  }

  .aw-item__value {
    grid-area: value;
  }

  .aw-item__message {
    grid-area: message;
  }
}

@media (max-width: 760px) {
  .aw__filters {
    align-items: stretch;
  }

  .aw-field,
  .aw-field__select {
    width: 100%;
  }

  .aw-item__main {
    grid-template-columns: 64px minmax(0, 1fr) auto;
    grid-template-areas:
      'level asset date'
      'rule rule rule'
      'value value value'
      'message message message';
  }
}
</style>
