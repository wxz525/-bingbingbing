import { defineComponent, ref } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { listMarketAssets, getMarketSeries } from '@/api/market'
import { useResearchAssets, type ResearchTab } from '@/composables/useResearchAssets'
import { alignReturns } from '@/utils/marketOverview'

vi.mock('@/api/market', () => ({ listMarketAssets: vi.fn(), getMarketSeries: vi.fn() }))
const asset = (name: string, field = 'close') => ({
  name, category: field === 'yield' ? '债券' : '指数', wind_code: name + '.TEST',
  field, row_count: 60, start_date: '2025-01-01', end_date: '2025-04-01',
})
afterEach(() => {
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('动态同步资产目录，支持按代码搜索、保留已有选择并移除失效资产', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  const items = [asset('A'), asset('B'), asset('C', 'yield')]
  vi.mocked(listMarketAssets).mockImplementation(async () => ({ items: [...items] }))
  vi.mocked(getMarketSeries).mockImplementation(async name => ({
    ...asset(name), points: [['2025-01-02', 1], ['2025-01-03', 2]],
  }))
  const view = mount(defineComponent({
    setup() {
      const tab = ref<ResearchTab>('correlation')
      return { tab, ...useResearchAssets(tab, () => true) }
    },
    template: '<div/>',
  }))
  try {
    await flushPromises()
    await vi.advanceTimersByTimeAsync(200)
    expect(view.vm.yields).toEqual(['C'])
    expect(Object.keys(view.vm.series)).toHaveLength(3)
    view.vm.toggle('C')
    items.push(asset('新增资产'))
    await vi.advanceTimersByTimeAsync(60000)
    view.vm.search = '新增资产.test'
    expect(view.vm.groups[0].items[0].name).toBe('新增资产')
    expect(view.vm.selected).toEqual(['A','B'])
    view.vm.toggle('新增资产')
    items.shift()
    await view.vm.refresh()
    expect(view.vm.selected).toEqual(['B','新增资产'])
    view.vm.tab = 'compare'
    await flushPromises()
    expect(view.vm.groups.flatMap(g => g.items.map(item => item.name))).not.toContain('C')
    expect(view.vm.limit).toBe(5)
    view.vm.tab = 'scenario'
    await flushPromises()
    expect(view.vm.selected).not.toContain('C')
  } finally { view.unmount() }
})

it('共同交易日过滤保留实际日期，利率从零起步时仍按基点差计算', () => {
  const aligned = alignReturns([
    { name:'价格', points:[['01',0],['02',10],['03',12],['04',15]] },
    { name:'利率', yieldSeries:true, points:[['01',1],['02',0],['04',0.25]] },
  ], 1)
  expect(aligned?.dates).toEqual(['04'])
  expect(aligned?.returns['价格']).toEqual([0.5])
  expect(aligned?.returns['利率']).toEqual([25])
})
