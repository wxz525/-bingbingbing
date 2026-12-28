import { describe, it, expect } from 'vitest'
import { shiftDay, shiftMonth, summarize } from '@/utils/macro'

describe('宏观数据', () => {
  it('按自然月回退并处理闰年', () => {
    expect(shiftMonth('2024-03-31', -1)).toBe('2024-02-29')
    expect(shiftMonth('2024-02-29', -12)).toBe('2023-02-28')
    expect(shiftDay('2026-01-01', -1)).toBe('2025-12-31')
  })
  it('以序列末日为界，按实际观测求均值和相邻观测涨幅', () => {
    const stat = summarize(
      [
        ['2025-01-01', 30],
        ['2026-03-31', 0],
        ['2026-04-03', 2],
        ['2026-04-30', 3],
      ],
      1,
    )
    expect(stat).toMatchObject({
      date: '2026-04-30',
      value: 3,
      low: 0,
      high: 3,
      mean: 5 / 3,
      change: 50,
    })
  })
  it('不将缺失或零基数转为涨幅', () => {
    expect(summarize([], 0)).toBeNull()
    expect(summarize([['2026-01-01', 0]], 0)?.change).toBeNull()
    expect(
      summarize(
        [
          ['2026-01-01', 0],
          ['2026-01-02', 1],
        ],
        0,
      )?.change,
    ).toBeNull()
  })
})
