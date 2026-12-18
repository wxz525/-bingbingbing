import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// 栏目视图全部替换为占位组件，避免挂载真实页面触发接口请求
vi.mock('@/views/MarketOverviewView.vue', () => ({ default: { template: '<div data-view="overview" />' } }))
vi.mock('@/views/MarketMonitorView.vue', () => ({ default: { template: '<div data-view="monitor" />' } }))
vi.mock('@/views/NewsCenterView.vue', () => ({ default: { template: '<div data-view="macro" />' } }))
vi.mock('@/views/RelationshipResearchView.vue', () => ({ default: { template: '<div data-view="research" />' } }))
vi.mock('@/views/PortfolioView.vue', () => ({ default: { template: '<div data-view="portfolio" />' } }))
vi.mock('@/views/MacroAnnotationView.vue', () => ({
  default: { template: '<div data-view="annotation" />' },
}))

async function loadApp() {
  vi.resetModules()
  const module = await import('@/App.vue')
  return module.default
}

function navLabels(wrapper: Awaited<ReturnType<typeof mount>>): string[] {
  return wrapper.findAll('.app-nav__item').map((item) => item.text())
}

beforeEach(() => {
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('App 内部标注入口隔离', () => {
  // App.vue 挂载会注册全部栏目视图，jsdom + Element Plus 在并行跑全量用例时
  // 首次挂载可能超过默认 5s，这里放宽到 20s，避免机器负载导致的假失败。
  it('默认（客户版）不显示内部标注入口', async () => {
    vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', '')
    const App = await loadApp()
    const wrapper = mount(App)
    expect(navLabels(wrapper)).not.toContain('事件标注（内部）')
    expect(wrapper.find('[data-view="annotation"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('显式开启后内部人员可见入口', async () => {
    vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', 'true')
    const App = await loadApp()
    const wrapper = mount(App)
    expect(navLabels(wrapper)).toContain('事件标注（内部）')
    wrapper.unmount()
  })

  it('URL 携带 section=annotation 时客户版回落到总览', async () => {
    vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', 'false')
    window.history.replaceState({}, '', '/?section=annotation')
    const App = await loadApp()
    const wrapper = mount(App)
    expect(wrapper.find('[data-view="annotation"]').exists()).toBe(false)
    expect(wrapper.find('.app-nav__item--active').text()).toBe('市场总览')
    wrapper.unmount()
  })
}, 20000)
