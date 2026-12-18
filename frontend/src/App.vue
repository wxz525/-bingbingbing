<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import logoDark from '@/assets/WANHUI_beige_dark.svg'
import logoLight from '@/assets/WANHUI_beige_light.svg'
import { useTheme } from '@/composables/useTheme'
import { isInternalAnnotationEnabled } from '@/config/internalTools'
import { readUrlQuery, writeUrlQuery } from '@/utils/urlState'
import MarketMonitorView from '@/views/MarketMonitorView.vue'
import MarketOverviewView from '@/views/MarketOverviewView.vue'
import MacroAnnotationView from '@/views/MacroAnnotationView.vue'
import NewsCenterView from '@/views/NewsCenterView.vue'
import PortfolioView from '@/views/PortfolioView.vue'
import RelationshipResearchView from '@/views/RelationshipResearchView.vue'

type SectionKey = 'overview' | 'monitor' | 'macro' | 'annotation' | 'research' | 'portfolio'
type MonitorView = 'market' | 'risk'
type ResearchTab = 'correlation' | 'compare' | 'ratios' | 'scenario'

/** 内部标注属内部工具：默认不进入客户导航，仅显式开关打开时可见 */
const internalAnnotationEnabled = isInternalAnnotationEnabled()

const SECTIONS: { key: SectionKey; label: string }[] = [
  { key: 'overview', label: '市场总览' },
  { key: 'monitor', label: '市场监控' },
  { key: 'macro', label: '宏观与事件' },
  ...(internalAnnotationEnabled
    ? [{ key: 'annotation' as SectionKey, label: '事件标注（内部）' }]
    : []),
  { key: 'research', label: '关联研究' },
  { key: 'portfolio', label: '投资组合' },
]

const { isDark, toggleTheme } = useTheme()

const logoUrl = computed(() => (isDark.value ? logoDark : logoLight))

function sectionFromQuery(value: string | null): SectionKey {
  const match = SECTIONS.find((item) => item.key === value)
  return match ? match.key : 'overview'
}

const initialQuery = readUrlQuery()
const initialSection = sectionFromQuery(initialQuery.get('section'))

const activeSection = ref<SectionKey>(initialSection)
/** 已访问过的栏目保持挂载，切换栏目时不丢失资产、区间与研究参数 */
const mountedSections = ref<SectionKey[]>([initialSection])
const monitorAsset = ref<string | null>(initialQuery.get('asset'))
const researchKey = ref<string | null>(null)
const monitorView = ref<MonitorView>(initialQuery.get('view') === 'risk' ? 'risk' : 'market')
const researchTab = ref<ResearchTab>('correlation')

/** 把栏目/视图/资产写入 URL query，刷新或分享链接后可恢复。 */
function syncUrl(mode: 'push' | 'replace' = 'replace'): void {
  writeUrlQuery(
    {
      section: activeSection.value,
      view: monitorView.value,
      asset: monitorAsset.value,
    },
    mode,
  )
}

function activate(section: SectionKey): void {
  // 内部标注在客户构建中不可访问，即使被外部代码或 URL 触发也回落到总览
  if (section === 'annotation' && !internalAnnotationEnabled) return
  if (!mountedSections.value.includes(section)) {
    mountedSections.value = [...mountedSections.value, section]
  }
  activeSection.value = section
}

function go(section: SectionKey): void {
  activate(section)
  window.scrollTo({ top: 0, behavior: 'auto' })
  syncUrl('push')
}

function onAssetChange(name: string): void {
  monitorAsset.value = name
  syncUrl('replace')
}

function openAsset(name: string): void {
  monitorAsset.value = name
  go('monitor')
}

function openResearch(key: string | null): void {
  researchKey.value = key
  go('research')
}

function openSection(section: SectionKey): void {
  go(section)
}

function openRisk(): void {
  monitorView.value = 'risk'
  go('monitor')
}

function openCorrelation(): void {
  researchTab.value = 'correlation'
  go('research')
}

function onPopState(): void {
  const query = readUrlQuery()
  activate(sectionFromQuery(query.get('section')))
  monitorView.value = query.get('view') === 'risk' ? 'risk' : 'market'
  monitorAsset.value = query.get('asset')
}

watch(monitorView, () => syncUrl('replace'))

onMounted(() => {
  window.addEventListener('popstate', onPopState)
  syncUrl('replace')
})

onBeforeUnmount(() => {
  window.removeEventListener('popstate', onPopState)
})
</script>

<template>
  <div class="app-shell" :class="{ 'finance-ui': activeSection !== 'annotation', 'quotes-page': activeSection === 'overview' }">
    <header class="app-bar">
      <div class="app-bar__inner">
        <button type="button" class="brand" aria-label="万惠 WANHUI 首页" @click="go('overview')">
          <img class="brand__logo" :src="logoUrl" alt="" width="56" height="50" />
          <span class="brand__text">
            <span class="brand__name">万惠</span>
            <span class="brand__en">WANHUI</span>
          </span>
        </button>

        <nav class="app-nav" aria-label="主导航">
          <button
            v-for="item in SECTIONS"
            :key="item.key"
            type="button"
            class="app-nav__item"
            :class="{ 'app-nav__item--active': activeSection === item.key }"
            :aria-current="activeSection === item.key ? 'page' : undefined"
            @click="go(item.key)"
          >
            {{ item.label }}
          </button>
        </nav>

        <div class="app-bar__actions">
          <button
            type="button"
            class="theme-toggle"
            :aria-label="isDark ? '切换为纯白主题' : '切换为纯黑主题'"
            :title="isDark ? '切换为纯白主题' : '切换为纯黑主题'"
            @click="toggleTheme"
          >
            <svg
              v-if="isDark"
              viewBox="0 0 24 24"
              width="20"
              height="20"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
            >
              <circle cx="12" cy="12" r="4.2" />
              <path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6" />
            </svg>
            <svg
              v-else
              viewBox="0 0 24 24"
              width="20"
              height="20"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
            >
              <path d="M20.2 14.3A8.4 8.4 0 0 1 9.7 3.8 8.5 8.5 0 1 0 20.2 14.3Z" />
            </svg>
          </button>
        </div>
      </div>
    </header>

    <main class="app-main">
      <section v-if="mountedSections.includes('overview')" v-show="activeSection === 'overview'">
        <MarketOverviewView
          @open-asset="openAsset"
          @open-section="openSection"
          @open-risk="openRisk"
          @open-correlation="openCorrelation"
        />
      </section>

      <section v-if="mountedSections.includes('monitor')" v-show="activeSection === 'monitor'">
        <MarketMonitorView
          v-model:view="monitorView"
          :initial-asset="monitorAsset"
          @asset-change="onAssetChange"
          @open-research="openResearch"
        />
      </section>

      <section v-if="mountedSections.includes('macro')" v-show="activeSection === 'macro'">
        <NewsCenterView />
      </section>

      <section v-if="mountedSections.includes('annotation')" v-show="activeSection === 'annotation'">
        <MacroAnnotationView />
      </section>

      <section v-if="mountedSections.includes('research')" v-show="activeSection === 'research'">
        <RelationshipResearchView :visible="activeSection === 'research'" :initial-key="researchKey" :initial-tab="researchTab" />
      </section>

      <section v-if="mountedSections.includes('portfolio')" v-show="activeSection === 'portfolio'">
        <PortfolioView @open-section="openSection" />
      </section>
    </main>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  background: var(--bg-page);
  color: var(--text-primary);
}

.app-bar {
  position: sticky;
  top: 0;
  z-index: 20;
  border-bottom: 1px solid var(--border);
  background: var(--bg-page);
}

.app-bar__inner {
  display: flex;
  align-items: center;
  gap: 32px;
  max-width: 1680px;
  margin: 0 auto;
  padding: 0 var(--space-page-x);
  height: 76px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
}

.brand__logo {
  width: 56px;
  height: 50px;
  object-fit: contain;
  flex: 0 0 auto;
}

.brand__text {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  line-height: 1.1;
}

.brand__name {
  font-size: var(--fs-brand);
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--text-primary);
}

.brand__en {
  font-size: 12px;
  font-weight: 500;
  letter-spacing: 0.18em;
  color: var(--text-muted);
}

.app-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
}

.app-nav__item {
  position: relative;
  padding: 8px 14px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: var(--fs-nav);
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease;
}

.app-nav__item:hover {
  color: var(--hover-text);
  background: var(--hover-bg);
}

.app-nav__item--active {
  background: var(--select-bg);
  box-shadow: inset 0 0 0 1px var(--select-border);
  color: var(--select-text);
  font-weight: 600;
}

.app-nav__item--active::after {
  content: '';
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: 0;
  height: 2px;
  border-radius: 2px;
  background: var(--select-border);
}

.app-bar__actions {
  display: flex;
  align-items: center;
  gap: 16px;
}

.theme-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: var(--bg-panel);
  color: var(--text-primary);
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.theme-toggle:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}

.theme-toggle:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.app-main {
  max-width: 1680px;
  margin: 0 auto;
  padding: 28px var(--space-page-x) 64px;
}

@media (max-width: 1180px) {
  .app-bar__inner {
    gap: 18px;
    height: auto;
    flex-wrap: wrap;
    padding-top: 12px;
    padding-bottom: 12px;
  }
}

@media (max-width: 760px) {
  .app-nav {
    order: 3;
    width: 100%;
  }

  .app-bar__actions {
    margin-left: auto;
  }
}
</style>
