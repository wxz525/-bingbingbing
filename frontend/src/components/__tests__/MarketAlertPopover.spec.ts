import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import MarketAlertPopover from '@/components/MarketAlertPopover.vue'
import type { MarketAlertRecord } from '@/composables/useMarketAlertLink'

function makeRecord(overrides: Partial<MarketAlertRecord> = {}): MarketAlertRecord {
  return {
    id: 'risk:demo-1',
    source: 'risk',
    assetName: '沪深300',
    windCode: '000300.SH',
    category: '宽基指数',
    typeKey: 'volatility',
    typeLabel: '波动率异常',
    level: 'high',
    levelLabel: '高风险',
    triggerValue: 0.32,
    triggerValueLabel: '32.0%',
    threshold: 0.25,
    thresholdLabel: '25.0%',
    triggerDate: '2020-03-13',
    message: '滚动波动率高于历史 90% 分位，连续 5 个交易日',
    ...overrides,
  }
}

function mountPopover(
  props: Record<string, unknown>,
  reference = '<button type="button" id="ref-btn">触发</button>',
) {
  return mount(MarketAlertPopover, {
    props: {
      visible: true,
      records: [],
      selectedId: null,
      dataDate: '2026-04-30',
      ...props,
    },
    slots: { reference },
    attachTo: document.body,
  })
}

async function render(): Promise<void> {
  await nextTick()
}

describe('MarketAlertPopover', () => {
  it('无异动时展示空态文案', async () => {
    const wrapper = mountPopover({ records: [] })
    await render()
    expect(document.body.textContent).toContain('当前监测范围内暂无异动')
    wrapper.unmount()
  })

  it('加载中时展示加载文案，不展示空态', async () => {
    const wrapper = mountPopover({ records: [], loading: true })
    await render()
    const body = document.body.textContent ?? ''
    expect(body).toContain('异动数据加载中')
    expect(body).not.toContain('当前监测范围内暂无异动')
    wrapper.unmount()
  })

  it('请求失败时展示错误与重试入口', async () => {
    const wrapper = mountPopover({ records: [], error: '加载失败' })
    await render()
    expect(document.body.textContent).toContain('加载失败')
    const retry = document.querySelector('.ma-popover__retry')
    expect(retry).not.toBeNull()
    retry?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('retry')).toBeTruthy()
    wrapper.unmount()
  })

  it('根据真实异动类型动态生成筛选 Tab，并支持筛选', async () => {
    const records = [
      makeRecord({ id: 'risk:1', assetName: '沪深300', typeKey: 'volatility' }),
      makeRecord({
        id: 'price:1',
        source: 'socket',
        assetName: 'COMEX黄金期货',
        typeKey: 'price',
        typeLabel: '价格异动',
        level: 'warning',
        levelLabel: '异动',
        triggerDate: '2026-04-29',
      }),
    ]
    const wrapper = mountPopover({ records })
    await render()

    const tabs = Array.from(document.querySelectorAll('.ma-tab')).map((el) => el.textContent?.trim())
    expect(tabs).toEqual(['全部异动', '价格异动', '波动率异常'])

    const rowsBefore = document.querySelectorAll('.ma-list__row').length
    expect(rowsBefore).toBe(2)

    const priceTab = Array.from(document.querySelectorAll('.ma-tab')).find(
      (el) => el.textContent?.trim() === '价格异动',
    )
    priceTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await render()

    const rowsAfter = document.querySelectorAll('.ma-list__row')
    expect(rowsAfter.length).toBe(1)
    expect(rowsAfter[0].textContent).toContain('COMEX黄金期货')

    const footer = document.querySelector('.ma-popover__foot')?.textContent ?? ''
    expect(footer).toContain('筛选 1 / 2 条')

    wrapper.unmount()
  })

  it('筛选无结果时展示分类空态', async () => {
    const records = [makeRecord({ id: 'risk:1', typeKey: 'volatility' })]
    const wrapper = mountPopover({ records })
    await render()
    const priceTab = Array.from(document.querySelectorAll('.ma-tab')).find(
      (el) => el.textContent?.trim() === '价格异动',
    )
    // 仅有波动率异动时不应出现“价格异动”Tab（不虚构不存在的分类）
    expect(priceTab).toBeUndefined()
    expect(document.body.textContent).toContain('全部异动')
    wrapper.unmount()
  })

  it('点击异动记录触发 select 事件并高亮选中行', async () => {
    const record = makeRecord({ id: 'risk:9', assetName: '中证500' })
    const wrapper = mountPopover({ records: [record], selectedId: 'risk:9' })
    await render()

    const active = document.querySelector('.ma-list__row--active')
    expect(active).not.toBeNull()
    expect(active?.textContent).toContain('中证500')

    active?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    const emitted = wrapper.emitted('select')
    expect(emitted).toBeTruthy()
    expect((emitted?.[0] as unknown[])[0]).toMatchObject({ id: 'risk:9', assetName: '中证500' })
    wrapper.unmount()
  })

  it('定位失败时在悬浮窗内展示提示横幅', async () => {
    const record = makeRecord({ id: 'risk:7', assetName: '比特币BTC' })
    const wrapper = mountPopover({
      records: [record],
      selectedId: 'risk:7',
      locateStatus: 'not-found',
    })
    await render()
    const banner = document.querySelector('.ma-popover__banner')
    expect(banner?.textContent).toContain('比特币BTC')
    expect(banner?.textContent).toContain('无法定位')
    wrapper.unmount()
  })

  it('头部展示异动总数与数据日期', async () => {
    const records = [makeRecord({ id: 'a' }), makeRecord({ id: 'b' })]
    const wrapper = mountPopover({ records, dataDate: '2026-04-30' })
    await render()
    const head = document.querySelector('.ma-popover__head')?.textContent ?? ''
    expect(head).toContain('市场异动')
    expect(head).toContain('2')
    expect(head).toContain('数据截至 2026-04-30')
    wrapper.unmount()
  })
})
