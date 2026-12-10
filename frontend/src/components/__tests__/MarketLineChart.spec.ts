import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import MarketLineChart from '@/components/MarketLineChart.vue'

const points: [string, number][] = [
  ['2020-03-09', 3500],
  ['2020-03-10', 3520],
  ['2020-03-11', 3480],
  ['2020-03-12', 3350],
  ['2020-03-13', 3210],
  ['2020-03-16', 3180],
]

function mountChart(alertMarker: { date: string; value: number } | null = null) {
  return mount(MarketLineChart, {
    props: { points, field: 'close', alertMarker },
  })
}

describe('MarketLineChart 异动标记', () => {
  it('未传入 alertMarker 时不渲染红色圆点', async () => {
    const wrapper = mountChart(null)
    await nextTick()
    expect(wrapper.find('circle.market-chart__alert-marker').exists()).toBe(false)
    wrapper.unmount()
  })

  it('传入 alertMarker 且日期命中时渲染唯一红色实心圆点', async () => {
    const wrapper = mountChart({ date: '2020-03-13', value: 3210 })
    await nextTick()
    const marker = wrapper.find('circle.market-chart__alert-marker')
    expect(marker.exists()).toBe(true)
    expect(marker.attributes('fill')).toBe('#FF354F')
    expect(marker.attributes('r')).toBe('4.5')
    expect(marker.attributes('stroke')).toBe('none')
    wrapper.unmount()
  })

  it('alertMarker 日期不在可视点中时不渲染标记（避免错误位置）', async () => {
    const wrapper = mountChart({ date: '2099-01-01', value: 100 })
    await nextTick()
    expect(wrapper.find('circle.market-chart__alert-marker').exists()).toBe(false)
    wrapper.unmount()
  })
})
