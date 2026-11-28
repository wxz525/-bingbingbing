import { describe, expect, it } from 'vitest'

import {
  alignReturns,
  annualizedVolatility,
  correlation,
  historicalPercentile,
  maxDrawdown,
  pairwiseCorrelations,
  periodStats,
  rollingStateSamples,
  rollingVolatility,
  validPoints,
  type Point,
} from '@/utils/marketOverview'

function buildSeries(start: number, days: number, step = 0.01): Point[] {
  return Array.from({ length: days }, (_, index) => {
    const date = new Date(Date.UTC(2024, 0, 1) + index * 24 * 60 * 60 * 1000)
      .toISOString()
      .slice(0, 10)
    return [date, start * (1 + step * index)] as Point
  })
}

describe('marketOverview 派生计算', () => {
  it('validPoints 过滤无效值', () => {
    const points = [
      ['2024-01-01', 1],
      ['2024-01-02', Number.NaN],
      ['2024-01-03', 2],
    ] as Point[]
    expect(validPoints(points)).toHaveLength(2)
  })

  it('periodStats 计算区间变化', () => {
    const stats = periodStats(buildSeries(100, 11, 0.01))
    expect(stats).not.toBeNull()
    expect(stats!.first).toBeCloseTo(100)
    expect(stats!.last).toBeCloseTo(110)
    expect(stats!.changePct).toBeCloseTo(0.1)
    expect(stats!.count).toBe(11)
  })

  it('样本不足时返回 null', () => {
    expect(periodStats([])).toBeNull()
    expect(periodStats([['2024-01-01', 1]])).toBeNull()
  })

  it('annualizedVolatility 对恒定收益序列为 0', () => {
    const points: Point[] = Array.from({ length: 40 }, (_, index) => [
      `2024-01-${String(index + 1).padStart(2, '0')}`,
      100,
    ])
    expect(annualizedVolatility(points)).toBe(0)
  })

  it('maxDrawdown 找到峰值到谷底的最大回撤', () => {
    const points: Point[] = [
      ['2024-01-01', 100],
      ['2024-01-02', 120],
      ['2024-01-03', 90],
      ['2024-01-04', 95],
    ]
    const result = maxDrawdown(points)
    expect(result).not.toBeNull()
    expect(result!.value).toBeCloseTo(-0.25)
    expect(result!.peakDate).toBe('2024-01-02')
    expect(result!.troughDate).toBe('2024-01-03')
  })

  it('correlation 对同步序列为 1，反向序列为 -1', () => {
    const base = Array.from({ length: 60 }, (_, index) => Math.sin(index / 3) * 0.01 + 0.001)
    const inverse = base.map((value) => -value)
    expect(correlation(base, base)).toBeCloseTo(1)
    expect(correlation(base, inverse)).toBeCloseTo(-1)
  })

  it('correlation 对零方差序列返回 null', () => {
    const flat = new Array(30).fill(0)
    expect(correlation(flat, flat)).toBeNull()
  })

  it('alignReturns 只保留共同交易日', () => {
    const a = buildSeries(100, 40, 0.005)
    const b = buildSeries(200, 40, 0.004).filter((_, index) => index !== 5 && index !== 6)
    const aligned = alignReturns(
      [
        { name: 'A', points: a },
        { name: 'B', points: b },
      ],
      10,
    )
    expect(aligned).not.toBeNull()
    expect(aligned!.dates).toHaveLength(37)
    expect(aligned!.returns.A).toHaveLength(37)
  })

  it('pairwiseCorrelations 按绝对值排序', () => {
    const a = buildSeries(100, 60, 0.01)
    const b = buildSeries(100, 60, 0.011)
    const c = buildSeries(100, 60, 0.01).map(([date, value], index) => [
      date,
      index % 2 === 0 ? value : value * 0.99,
    ]) as Point[]
    const aligned = alignReturns(
      [
        { name: 'A', points: a },
        { name: 'B', points: b },
        { name: 'C', points: c },
      ],
      10,
    )
    const pairs = pairwiseCorrelations(aligned!)
    expect(pairs.length).toBe(3)
    expect(Math.abs(pairs[0].value)).toBeGreaterThanOrEqual(Math.abs(pairs[1].value))
  })

  it('historicalPercentile 计算相对位置', () => {
    const sample = Array.from({ length: 100 }, (_, index) => index)
    expect(historicalPercentile(50, sample)).toBeCloseTo(51)
    expect(historicalPercentile(50, [1, 2, 3])).toBeNull()
  })

  it('rollingStateSamples 与 rollingVolatility 输出真实派生序列', () => {
    const points = buildSeries(100, 200, 0.002)
    const samples = rollingStateSamples(points, 40, 10)
    expect(samples.length).toBeGreaterThan(10)
    expect(samples[0].changePct).toBeGreaterThan(0)
    expect(samples[0].volatility).toBeGreaterThanOrEqual(0)

    const volSeries = rollingVolatility(points, 20)
    expect(volSeries.length).toBe(points.length - 20)
    expect(volSeries[0][0]).toBe(points[20][0])
  })
})
