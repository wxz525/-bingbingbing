<script setup lang="ts">
import { computed } from 'vue'

import { useAlertWorkspace } from '@/composables/useAlertWorkspace'

const { filteredTotal, summary, scopeText, loading, error } = useAlertWorkspace()

const statusText = computed(() => {
  if (error.value) {
    return '预警数据加载失败'
  }
  if (loading.value && !summary.value) {
    return '加载中…'
  }
  return ''
})

function scrollToDetail(): void {
  document.getElementById('alert-workspace')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
</script>

<template>
  <section class="abs" aria-label="今日预警概况">
    <h2 class="abs__heading">预警与风险</h2>

    <div class="abs__stats">
      <span class="abs__item abs__item--range">{{ scopeText }}</span>
      <span class="abs__item">事件 <b>{{ filteredTotal }}</b></span>
      <span class="abs__item">高风险 <b class="is-high">{{ summary?.high ?? 0 }}</b></span>
      <span class="abs__item">提示 <b class="is-warning">{{ summary?.warning ?? 0 }}</b></span>
      <span class="abs__item">资产 <b>{{ summary?.assets ?? 0 }}</b></span>
      <span v-if="statusText" class="abs__status">{{ statusText }}</span>
    </div>

    <button type="button" class="abs__more" @click="scrollToDetail">明细 ↓</button>
  </section>
</template>

<style scoped>
.abs {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  padding: 10px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  background: var(--bg-panel-2);
}

.abs__heading {
  flex: 0 0 auto;
  margin: 0;
  font-size: var(--fs-h2);
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
}

.abs__stats {
  display: flex;
  flex: 1;
  align-items: center;
  gap: 4px 16px;
  min-width: 0;
  overflow-x: auto;
  font-size: var(--fs-aux);
  color: var(--text-muted);
  white-space: nowrap;
  scrollbar-width: none;
}

.abs__stats::-webkit-scrollbar {
  display: none;
}

.abs__item b {
  margin-left: 4px;
  font-size: 15px;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.abs__item b.is-high {
  color: var(--up);
}

.abs__item b.is-warning {
  color: var(--gold);
}

.abs__item--range {
  color: var(--text-faint);
}

.abs__status {
  color: var(--orange);
  font-size: 12px;
}

.abs__more {
  flex: 0 0 auto;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.abs__more:hover {
  border-color: var(--select-border);
  background: var(--select-bg);
}

@media (max-width: 760px) {
  .abs {
    gap: 10px;
    padding: 8px 14px;
  }

  .abs__heading {
    font-size: var(--fs-body);
  }

  .abs__item--range {
    display: none;
  }
}
</style>
