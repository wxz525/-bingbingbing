import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import MarketOverviewView from '@/views/MarketOverviewView.vue'

vi.mock('@/api/market', () => ({
  listMarketAssets: async () => ({
    items: ['沪深300', '中证500'].map(name => ({ name, category: '中国权益', field: 'close' })),
  }),
  getMarketRanking: async () => ({ items: [] }),
  getMarketSeries: async (name: string) => ({
    points: [['2026-01-01', 980], ['2026-08-01', 1100], ['2026-08-10', name === '沪深300' ? 1200 : 1300]],
  }),
}))
vi.mock('@/api/calendar', () => ({ getCalendarEvents: async () => ({ total: 0 }) }))

it('切换资产和区间后更新价格与极值，并在重新打开时保留本地自选', async () => {
  localStorage.clear()
  const view = mount(MarketOverviewView)
  await flushPromises()
  expect(view.get('.quote-price').text()).toBe('1,200.00')
  await view.findAll('.markets-row')[1].trigger('click')
  expect(view.get('.quote-price').text()).toBe('1,300.00')
  expect(view.get('.market-state__aux').text()).toContain('980.00')
  await view.findAll('.market-state__ranges button')[2].trigger('click')
  expect(view.get('.market-state__aux').text()).toContain('1,100.00')
  expect(view.get('.market-state__aux').text()).not.toContain('980.00')
  await view.get('.favorite').trigger('click')
  view.unmount()
  const reopened = mount(MarketOverviewView)
  await flushPromises()
  await reopened.findAll('.list-filter button')[1].trigger('click')
  expect(reopened.findAll('.markets-row')).toHaveLength(1)
  expect(reopened.get('.markets-row').text()).toContain('中证500')
  reopened.unmount()
  localStorage.clear()
})

it('先加载首屏资产，优先补齐刚选中的资产，卸载后停止请求', async () => {
  const api = await import('@/api/market')
  const names = ['沪深300', ...Array.from({ length: 12 }, (_, i) => '资产' + i)]
  const list = vi.spyOn(api, 'listMarketAssets').mockResolvedValueOnce({
    items: names.map(name => ({
      name, category: '中国权益', field: 'close', wind_code: null,
      start_date: '2026-01-01', end_date: '2026-08-10', row_count: 3,
    })),
  })
  const series = vi.spyOn(api, 'getMarketSeries')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const view = mount(MarketOverviewView)
  try {
    await flushPromises()
    expect(series).toHaveBeenCalledTimes(9)
    await view.findAll('.markets-row')[12].trigger('click')
    expect(view.text()).toContain('行情序列加载中')
    await vi.advanceTimersByTimeAsync(1600)
    expect(series.mock.calls[9][0]).toBe('资产11')
    expect(view.get('.quote-price').text()).toBe('1,300.00')
    view.unmount()
    await vi.advanceTimersByTimeAsync(3200)
    expect(series).toHaveBeenCalledTimes(11)
  } finally {
    vi.useRealTimers()
    list.mockRestore()
    series.mockRestore()
  }
})
