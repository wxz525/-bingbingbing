import { describe, expect, it } from 'vitest'

import type { Point } from '@/utils/marketOverview'
import {
  alignPrices,
  assetEligibility,
  assetPerformance,
  computePortfolio,
  equalWeights,
  portfolioCorrelation,
  slicePointsByDays,
  validatePortfolio,
  type PortfolioWeight,
} from '@/utils/portfolio'

function dateAt(index: number): string {
  return new Date(Date.UTC(2024, 0, 1) + index * 24 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10)
}

function buildPoints(values: number[], startIndex = 0): Point[] {
  return values.map((value, index) => [dateAt(startIndex + index), value])
}

describe('portfolio 组合派生计算', () => {
  it('等权权重合计严格为 100', () => {
    for (const names of [
      ['A', 'B'],
      ['A', 'B', 'C'],
      ['A', 'B', 'C', 'D', 'E', 'F', 'G'],
      ['A'],
    ]) {
      const weights = equalWeights(names)
      const total = weights.reduce((sum, item) => sum + item.weight, 0)
      expect(total).toBeCloseTo(100)
      expect(weights).toHaveLength(names.length)
    }
  })

  it('权重校验覆盖数量、负值、超限与合计', () => {
    expect(validatePortfolio([]).valid).toBe(false)
    expect(validatePortfolio([{ name: 'A', weight: 100 }]).message).toContain('至少')
    expect(
      validatePortfolio([
        { name: 'A', weight: 50 },
        { name: 'B', weight: 40 },
      ]).valid,
    ).toBe(false)
    expect(
      validatePortfolio([
        { name: 'A', weight: 50 },
        { name: 'B', weight: 50 },
      ]).valid,
    ).toBe(true)
    expect(
      validatePortfolio([
        { name: 'A', weight: -10 },
        { name: 'B', weight: 110 },
      ]).message,
    ).toMatch(/权重|超过/)
    expect(
      validatePortfolio(
        Array.from({ length: 9 }, (_, index) => ({ name: `A${index}`, weight: 100 / 9 })),
      ).valid,
    ).toBe(false)
  })

  it('资产可参与性识别收益率与外汇序列', () => {
    expect(
      assetEligibility({ name: '美国10年期国债收益率', category: '全球债券', field: 'yield' })
        .eligible,
    ).toBe(false)
    expect(assetEligibility({ name: '美元指数DXY', category: '外汇', field: 'close' }).eligible).toBe(
      false,
    )
    expect(assetEligibility({ name: '沪深300', category: '中国权益', field: 'close' }).eligible).toBe(
      true,
    )
    expect(
      assetEligibility({ name: 'COMEX黄金期货', category: '大宗商品', field: 'close' }).caveat,
    ).toContain('换月')
  })

  it('日期对齐只保留共同有效交易日', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([10, 11, 12], 0) },
        { name: 'B', points: buildPoints([20, 21, 22], 1) },
      ],
      2,
    )
    expect(aligned).not.toBeNull()
    expect(aligned!.dates).toEqual([dateAt(1), dateAt(2)])
    expect(aligned!.prices.A).toEqual([11, 12])
    expect(aligned!.prices.B).toEqual([20, 21])

    expect(
      alignPrices(
        [
          { name: 'A', points: buildPoints([10, 11], 0) },
          { name: 'B', points: buildPoints([20, 21], 5) },
        ],
        1,
      ),
    ).toBeNull()
  })

  it('排除无效价格后再对齐', () => {
    const aligned = alignPrices(
      [
        {
          name: 'A',
          points: [
            [dateAt(0), 10],
            [dateAt(1), Number.NaN],
            [dateAt(2), 12],
          ],
        },
        { name: 'B', points: buildPoints([20, 21, 22], 0) },
      ],
      1,
    )
    expect(aligned!.dates).toEqual([dateAt(0), dateAt(2)])
  })

  it('固定权重日度再平衡的累计收益正确', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([100, 110, 121]) },
        { name: 'B', points: buildPoints([100, 100, 100]) },
      ],
      1,
    )!
    const result = computePortfolio(
      aligned,
      [
        { name: 'A', weight: 50 },
        { name: 'B', weight: 50 },
      ],
      'B',
    )
    expect(result).not.toBeNull()
    expect(result!.values).toHaveLength(3)
    expect(result!.values[1]).toBeCloseTo(1.05)
    expect(result!.values[2]).toBeCloseTo(1.1025)
    expect(result!.cumulativeReturn).toBeCloseTo(0.1025)
    expect(result!.benchmarkReturn).toBeCloseTo(0)
    expect(result!.benchmarkValues).toEqual([1, 1, 1])
  })

  it('恒定组合收益的年化波动率为 0', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([100, 110, 121]) },
        { name: 'B', points: buildPoints([100, 100, 100]) },
      ],
      1,
    )!
    const result = computePortfolio(aligned, [
      { name: 'A', weight: 50 },
      { name: 'B', weight: 50 },
    ])
    expect(result!.annualizedVolatility).toBeCloseTo(0)
  })

  it('最大回撤相对历史最高净值计算', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([100, 120, 90]) },
        { name: 'B', points: buildPoints([100, 120, 90]) },
      ],
      1,
    )!
    const result = computePortfolio(aligned, [
      { name: 'A', weight: 50 },
      { name: 'B', weight: 50 },
    ])
    expect(result!.maxDrawdown).toBeCloseTo(-0.25)
    expect(result!.maxDrawdownPeakDate).toBe(dateAt(1))
    expect(result!.maxDrawdownTroughDate).toBe(dateAt(2))
  })

  it('权重合计不为 100 时拒绝计算', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([100, 101]) },
        { name: 'B', points: buildPoints([100, 101]) },
      ],
      1,
    )!
    expect(
      computePortfolio(aligned, [
        { name: 'A', weight: 60 },
        { name: 'B', weight: 50 },
      ]),
    ).toBeNull()
  })

  it('资产表现与内部相关性使用同一对齐日期', () => {
    const aligned = alignPrices(
      [
        { name: 'A', points: buildPoints([100, 110, 121]) },
        { name: 'B', points: buildPoints([100, 100, 100]) },
      ],
      1,
    )!
    const weights: PortfolioWeight[] = [
      { name: 'A', weight: 50 },
      { name: 'B', weight: 50 },
    ]
    const stats = assetPerformance(aligned, weights)
    expect(stats[0].cumulativeReturn).toBeCloseTo(0.21)
    expect(stats[1].cumulativeReturn).toBeCloseTo(0)

    const matrix = portfolioCorrelation(
      alignPrices(
        [
          {
            name: 'A',
            points: buildPoints(Array.from({ length: 25 }, (_, index) => 100 * 1.01 ** index)),
          },
          {
            name: 'B',
            points: buildPoints(
              Array.from({ length: 25 }, (_, index) => 100 * (1 + Math.sin(index / 2) * 0.05)),
            ),
          },
        ],
        1,
      )!,
      ['A', 'B'],
    )
    expect(matrix[0][0]).toBe(1)
    expect(matrix[1][1]).toBe(1)
    expect(matrix[0][1]).toBeGreaterThan(-1)
    expect(matrix[0][1]).toBeLessThan(1)
  })

  it('按自然日截取价格序列', () => {
    const points = buildPoints([1, 2, 3, 4, 5], 0)
    expect(slicePointsByDays(points, null)).toHaveLength(5)
    const sliced = slicePointsByDays(points, 2)
    expect(sliced[sliced.length - 1][0]).toBe(dateAt(4))
    expect(sliced.length).toBeLessThan(points.length)
  })
})
