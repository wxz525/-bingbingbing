import { describe, expect, it } from 'vitest'

import {
  PLAN_SCHEMA_VERSION,
  PLAN_STORAGE_KEY,
  REBALANCE_RULE,
  amountOf,
  analysisWeights,
  clonePlan,
  createPlan,
  loadPlans,
  parsePlanPayload,
  planStateSignature,
  sanitizeAmount,
  savePlans,
  splitEvenly,
  summarizeBudget,
  validateAllocation,
  weightOf,
  type PortfolioPlan,
} from '@/utils/portfolioPlans'

function memoryStorage(): Storage {
  const map = new Map<string, string>()
  return {
    get length() {
      return map.size
    },
    clear() {
      map.clear()
    },
    getItem(key: string) {
      return map.get(key) ?? null
    },
    key(index: number) {
      return [...map.keys()][index] ?? null
    },
    removeItem(key: string) {
      map.delete(key)
    },
    setItem(key: string, value: string) {
      map.set(key, value)
    },
  } as unknown as Storage
}

function samplePlan(overrides: Partial<PortfolioPlan> = {}): PortfolioPlan {
  return {
    id: 'plan-sample',
    name: '均衡配置',
    budget: 100000,
    assets: [
      { name: '沪深300', amount: 40000, weight: 40 },
      { name: '标普500', amount: 60000, weight: 60 },
    ],
    range: '1y',
    benchmark: '沪深300',
    rebalance: REBALANCE_RULE,
    createdAt: '2026-01-01T00:00:00.000Z',
    updatedAt: '2026-01-01T00:00:00.000Z',
    ...overrides,
  }
}

describe('预算与金额换算', () => {
  it('等额分配处理四舍五入尾差，合计与预算一致', () => {
    const amounts = splitEvenly(100000, 3)
    expect(amounts).toEqual([33333.34, 33333.33, 33333.33])
    expect(amounts.reduce((sum, item) => sum + item, 0)).toBeCloseTo(100000, 2)
  })

  it('等额分配可整除时不产生尾差', () => {
    expect(splitEvenly(100000, 4)).toEqual([25000, 25000, 25000, 25000])
  })

  it('金额与权重互相换算', () => {
    expect(weightOf(40000, 100000)).toBe(40)
    expect(amountOf(40, 100000)).toBe(40000)
    expect(weightOf(0, 0)).toBe(0)
    expect(amountOf(30, 0)).toBe(0)
  })

  it('非法输入不产生负数或 NaN', () => {
    expect(sanitizeAmount(-100)).toBe(0)
    expect(sanitizeAmount('abc')).toBe(0)
    expect(sanitizeAmount(12.345)).toBe(12.35)
  })

  it('预算状态区分未分配、已分配与超额', () => {
    expect(summarizeBudget([{ amount: 40000 }, { amount: 50000 }], 100000).status).toBe('under')
    expect(summarizeBudget([{ amount: 40000 }, { amount: 60000 }], 100000).status).toBe('exact')
    const over = summarizeBudget([{ amount: 60000 }, { amount: 60000 }], 100000)
    expect(over.status).toBe('over')
    expect(over.remaining).toBe(-20000)
    expect(over.weightTotal).toBe(120)
    expect(summarizeBudget([], 100000).status).toBe('empty')
  })
})

describe('生成前校验', () => {
  it('预算未分配完成时禁止生成并给出剩余金额', () => {
    const check = validateAllocation(
      [
        { name: '沪深300', amount: 40000 },
        { name: '标普500', amount: 50000 },
      ],
      100000,
    )
    expect(check.valid).toBe(false)
    expect(check.message).toContain('10000.00')
    expect(check.message).toContain('未分配')
  })

  it('预算超额时明确提示并禁止生成', () => {
    const check = validateAllocation(
      [
        { name: '沪深300', amount: 70000 },
        { name: '标普500', amount: 60000 },
      ],
      100000,
    )
    expect(check.valid).toBe(false)
    expect(check.message).toContain('超出模拟总预算')
  })

  it('全部分配完成时通过校验', () => {
    const check = validateAllocation(
      [
        { name: '沪深300', amount: 40000 },
        { name: '标普500', amount: 60000 },
      ],
      100000,
    )
    expect(check.valid).toBe(true)
    expect(check.message).toBe('预算已全部分配')
  })

  it('资产数量与零预算不通过校验', () => {
    expect(
      validateAllocation([{ name: '沪深300', amount: 100000 }], 100000).valid,
    ).toBe(false)
    expect(
      validateAllocation(
        [
          { name: '沪深300', amount: 0 },
          { name: '标普500', amount: 0 },
        ],
        0,
      ).valid,
    ).toBe(false)
  })

  it('有效权重合计精确为 100', () => {
    const weights = analysisWeights(
      [
        { name: '沪深300', amount: 33330 },
        { name: '标普500', amount: 33330 },
        { name: '恒生指数', amount: 33340 },
      ],
      100000,
    )
    const total = weights.reduce((sum, item) => sum + item.weight, 0)
    expect(total).toBeCloseTo(100, 6)
  })
})

describe('方案创建与复制', () => {
  it('创建方案时按预算计算权重并写入时间戳', () => {
    const plan = createPlan({
      name: '  高成长配置  ',
      budget: 200000,
      assets: [
        { name: '纳斯达克100', code: 'NDX.GI', amount: 120000 },
        { name: '创业板指', amount: 80000 },
      ],
      range: '3y',
      benchmark: '沪深300',
    })
    expect(plan.name).toBe('高成长配置')
    expect(plan.rebalance).toBe(REBALANCE_RULE)
    expect(plan.assets.map((asset) => asset.weight)).toEqual([60, 40])
    expect(plan.assets[0].code).toBe('NDX.GI')
    expect(plan.createdAt).toBe(plan.updatedAt)
  })

  it('复制方案生成独立 ID 与独立资产数组', () => {
    const source = samplePlan()
    const copy = clonePlan(source, '均衡配置 副本')
    expect(copy.id).not.toBe(source.id)
    expect(copy.assets).not.toBe(source.assets)
    copy.assets[0].amount = 1
    expect(source.assets[0].amount).toBe(40000)
  })

  it('配置签名能识别金额与预算变化', () => {
    const plan = samplePlan()
    const base = planStateSignature(plan)
    expect(
      planStateSignature({
        budget: plan.budget,
        range: plan.range,
        benchmark: plan.benchmark,
        assets: plan.assets,
      }),
    ).toBe(base)
    expect(
      planStateSignature({
        budget: plan.budget,
        range: plan.range,
        benchmark: plan.benchmark,
        assets: [
          { name: '沪深300', amount: 40001 },
          { name: '标普500', amount: 60000 },
        ],
      }),
    ).not.toBe(base)
    expect(
      planStateSignature({
        budget: 120000,
        range: plan.range,
        benchmark: plan.benchmark,
        assets: plan.assets,
      }),
    ).not.toBe(base)
  })
})

describe('本地存储', () => {
  it('保存后可重新读取', () => {
    const storage = memoryStorage()
    const plans = [samplePlan()]
    expect(savePlans(plans, storage).ok).toBe(true)
    const loaded = loadPlans(storage)
    expect(loaded.plans).toHaveLength(1)
    expect(loaded.plans[0].name).toBe('均衡配置')
    expect(loaded.notice).toBe('')
  })

  it('损坏数据被忽略并给出提示', () => {
    const storage = memoryStorage()
    storage.setItem(PLAN_STORAGE_KEY, '{not-json')
    const loaded = loadPlans(storage)
    expect(loaded.plans).toEqual([])
    expect(loaded.notice).toContain('无法解析')
  })

  it('过滤无法识别的方案条目', () => {
    const raw = JSON.stringify({
      version: PLAN_SCHEMA_VERSION,
      items: [samplePlan(), { id: 'broken' }, null],
    })
    const parsed = parsePlanPayload(raw)
    expect(parsed.plans).toHaveLength(1)
    expect(parsed.notice).toContain('2 条')
  })

  it('旧版本数据仍读取可识别方案并提示版本差异', () => {
    const raw = JSON.stringify({ version: 0, items: [samplePlan()] })
    const parsed = parsePlanPayload(raw)
    expect(parsed.plans).toHaveLength(1)
    expect(parsed.notice).toContain('不同版本')
  })

  it('本地存储不可用时给出明确提示', () => {
    const loaded = loadPlans(null)
    expect(loaded.plans).toEqual([])
    expect(loaded.notice).toContain('不可用本地存储')
    expect(savePlans([], null).ok).toBe(false)
  })
})
