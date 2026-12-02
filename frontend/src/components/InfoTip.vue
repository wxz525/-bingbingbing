<script setup lang="ts">
withDefaults(defineProps<{ text: string; label?: string }>(), { label: '查看说明' })
</script>

<template>
  <el-tooltip :content="text" placement="top" effect="dark" :show-after="120">
    <span class="info-tip" role="img" :aria-label="label" tabindex="0">i</span>
  </el-tooltip>
</template>

<style scoped>
.info-tip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 15px;
  height: 15px;
  margin-left: 5px;
  border: 1px solid var(--border-strong);
  border-radius: 50%;
  color: var(--text-secondary);
  font-size: 10px;
  font-weight: 600;
  font-style: normal;
  line-height: 1;
  cursor: help;
  user-select: none;
  vertical-align: 1px;
}

.info-tip:hover,
.info-tip:focus-visible {
  border-color: var(--text-secondary);
  color: var(--text-primary);
}
</style>
