import { describe, expect, it } from 'vitest'

import type { Point } from '@/utils/marketOverview'
import {
  MIN_SCENARIO_SAMPLES,
  MIN_THRESHOLD_SAMPLES,
  classifyScenario,
  computeScenarioSeries,
  median,
  rollingReturnSeries,
  rollingVolatilitySeries,
  scenarioEvents,
  scenarioPerformance,
  summarizeScenarios,
  type ScenarioKey,
  type ScenarioPoint,
} from '@/utils/scenarioAnalysis'

function dateAt(daysFromStart: number): string {
  return new Date(Date.UTC(2024, 0, 1) + daysFromStart * 24 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10)
}

function buildPoints(values: number[]): Point[] {
  return values.map((value, index) => [dateAt(index), value])
}

function scenarioRow(
  index: number,
  key: ScenarioKey | null,
  price = 100,
): ScenarioPoint {
  return {
    date: dateAt(index),
    price,
    ret: key && key.startsWith('up') ? 0.05 : -0.05,
    vol: key && key.endsWith('high') ? 0.3 : 0.1,
    threshold: 0.2,
    scenario: key,
  }
}

describe('scenarioAnalysis 规则型情境', () => {
  it('median 处理奇偶与空样本', () => {
    expect(median([3, 1, 2])).toBe(2)
    expect(median([4, 1, 3, 2])).toBe(2.5)
    expect(median([])).toBeNull()
  })

  it('滚动收益率按窗口计算', () => {
    const points = buildPoints([100, 110, 121])
    const series = rollingReturnSeries(points, 1)
    expect(series).toHaveLength(2)
    expect(series[0][1]).toBeCloseTo(0.1)
    expect(series[1][1]).toBeCloseTo(0.1)

    const longWindow = rollingReturnSeries(points, 2)
    expect(longWindow).toHaveLength(1)
    expect(longWindow[0][1]).toBeCloseTo(0.21)
  })

  it('滚动波动率对恒定收益序列为 0', () => {
    const points = buildPoints([100, 110, 121, 133.1])
    const series = rollingVolatilitySeries(points, 2)
    expect(series).toHaveLength(2)
    expect(series[0][1]).toBeCloseTo(0)
  })

  it('情境分类覆盖四种组合与边界规则', () => {
    expect(classifyScenario(0.05, 0.3, 0.2)).toBe('up-high')
    expect(classifyScenario(0.05, 0.1, 0.2)).toBe('up-low')
    expect(classifyScenario(-0.05, 0.3, 0.2)).toBe('down-high')
    expect(classifyScenario(-0.05, 0.1, 0.2)).toBe('down-low')
    // 零收益不分类
    expect(classifyScenario(0, 0.1, 0.2)).toBeNull()
    // 阈值样本不足不分类
    expect(classifyScenario(0.05, 0.3, null)).toBeNull()
    // 波动率恰好等于阈值视为高波动
    expect(classifyScenario(0.05, 0.2, 0.2)).toBe('up-high')
  })

  it('阈值只使用历史已实现波动率，不使用未来数据', () => {
    const values = [100, 101, 99, 104, 102, 108, 105, 111, 109, 115, 112, 118]
    const series = computeScenarioSeries(buildPoints(values), 2, 2)
    expect(series.length).toBeGreaterThan(3)
    // 前两个波动率样本建立阈值前不产生标签
    expect(series[0].threshold).toBeNull()
    expect(series[0].scenario).toBeNull()
    expect(series[1].threshold).toBeNull()
    expect(series[1].scenario).toBeNull()
    // 第三行阈值应等于前两行波动率的中位数
    const expected = median([series[0].vol, series[1].vol])
    expect(series[2].threshold).toBeCloseTo(expected as number)
    // 每行阈值等于此前所有波动率的中位数，不包含自身
    const vols: number[] = []
    for (let index = 0; index < series.length; index += 1) {
      if (index < 2) {
        expect(series[index].threshold).toBeNull()
      } else {
        expect(series[index].threshold).toBeCloseTo(median(vols) as number)
      }
      vols.push(series[index].vol)
    }
  })

  it('默认最小阈值样本约束导致早期不分类', () => {
    const values = Array.from({ length: 120 }, (_, index) =>
      100 * (1 + Math.sin(index / 3) * 0.1),
    )
    const series = computeScenarioSeries(buildPoints(values))
    const firstClassified = series.findIndex((point) => point.scenario !== null)
    expect(firstClassified).toBeGreaterThanOrEqual(MIN_THRESHOLD_SAMPLES)
  })

  it('零收益与数据缺失不生成标签', () => {
    const flat = computeScenarioSeries(buildPoints(Array(80).fill(100)), 5, 2)
    expect(flat.every((point) => point.scenario === null)).toBe(true)

    const missing: Point[] = buildPoints([100, 101, 102, Number.NaN, 104, 105, 106, 107])
    const series = computeScenarioSeries(missing, 1, 1)
    expect(series.every((point) => Number.isFinite(point.price))).toBe(true)
  })

  it('连续相同情境合并为事件，未分类日期中断事件', () => {
    const series = [
      scenarioRow(0, 'up-low'),
      scenarioRow(1, 'up-low'),
      scenarioRow(2, 'up-low'),
      scenarioRow(3, null),
      scenarioRow(4, 'up-low'),
      scenarioRow(5, 'down-high'),
      scenarioRow(6, 'down-high'),
    ]
    const events = scenarioEvents(series)
    expect(events).toHaveLength(3)
    expect(events[0]).toMatchObject({ key: 'up-low', days: 3, start: dateAt(0), end: dateAt(2) })
    expect(events[1]).toMatchObject({ key: 'up-low', days: 1 })
    expect(events[2]).toMatchObject({ key: 'down-high', days: 2 })
  })

  it('情境统计的占比合计为 1，并计算持续天数', () => {
    const series = [
      scenarioRow(0, 'up-low'),
      scenarioRow(1, 'up-low'),
      scenarioRow(2, 'up-high'),
      scenarioRow(3, null),
      scenarioRow(4, 'down-low'),
      scenarioRow(5, 'down-high'),
    ]
    const summary = summarizeScenarios(series)
    const totalShare = summary.reduce((sum, item) => sum + item.share, 0)
    expect(totalShare).toBeCloseTo(1)
    const upLow = summary.find((item) => item.key === 'up-low')
    expect(upLow?.dayCount).toBe(2)
    expect(upLow?.eventCount).toBe(1)
    expect(upLow?.avgDuration).toBe(2)
    expect(upLow?.maxDuration).toBe(2)
  })

  it('情境表现使用同日资产收益并在样本不足时标注', () => {
    const series = Array.from({ length: 25 }, (_, index) => scenarioRow(index + 1, 'up-low'))
    const assetPoints: Point[] = Array.from({ length: 26 }, (_, index) => [
      dateAt(index),
      100 * 1.01 ** index,
    ])

    const performance = scenarioPerformance('测试资产', assetPoints, series, 'up-low')
    expect(performance.sufficient).toBe(true)
    expect(performance.samples).toBe(25)
    expect(performance.avgDailyReturn).toBeCloseTo(0.01)
    expect(performance.positiveRatio).toBe(1)

    const insufficient = scenarioPerformance(
      '测试资产',
      assetPoints,
      series.slice(0, MIN_SCENARIO_SAMPLES - 1),
      'up-low',
    )
    expect(insufficient.sufficient).toBe(false)
    expect(insufficient.avgDailyReturn).toBeNull()
  })

  it('情境表现忽略资产缺失日期', () => {
    const series = Array.from({ length: 23 }, (_, index) => scenarioRow(index, 'down-low'))
    const assetPoints = buildPoints(Array.from({ length: 23 }, (_, index) => 200 - index))
    const filtered = assetPoints.filter((point) => point[0] !== dateAt(5))
    const performance = scenarioPerformance('缺失样本', filtered, series, 'down-low')
    expect(performance.samples).toBe(21)
    expect(performance.sufficient).toBe(true)
  })
})
