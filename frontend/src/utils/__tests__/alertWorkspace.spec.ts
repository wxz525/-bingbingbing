import { describe, expect, it } from 'vitest'

import type { RiskEvent } from '@/composables/useMarketRiskEvents'
import type { PipelineAlert } from '@/types/pipeline'
import {
  formatRuleThreshold,
  formatRuleValue,
  mergeAlertSources,
  quickTradingRange,
  sortWorkspaceAlerts,
  summarizeRange,
  toWorkspaceAlert,
  type WorkspaceAlert,
} from '@/utils/alertWorkspace'

function alert(overrides: Partial<PipelineAlert> = {}): PipelineAlert {
  return {
    id: 1,
    trade_date: '2026-04-20',
    rule: 'PRICE_MOVE',
    level: 'warning',
    scope: '沪深300',
    value: 0.031,
    threshold: 0.03,
    message: '沪深300 单日上涨 3.10%',
    created_at: '2026-04-20T08:00:00+08:00',
    task_id: null,
    ...overrides,
  }
}

function riskEvent(overrides: Partial<RiskEvent> = {}): RiskEvent {
  return {
    id: '沪深300-2026-04-10-2026-04-12',
    asset: '沪深300',
    category: 'A股指数',
    level: 'elevated',
    startDate: '2026-04-10',
    endDate: '2026-04-12',
    days: 3,
    peakDate: '2026-04-11',
    peakValue: 0.42,
    threshold: 0.35,
    points: [],
    ...overrides,
  }
}

function workspaceAlert(overrides: Partial<WorkspaceAlert> = {}): WorkspaceAlert {
  return {
    ...toWorkspaceAlert(alert()),
    ...overrides,
  }
}

describe('alertWorkspace 格式化', () => {
  it('按规则口径格式化触发值与阈值', () => {
    expect(formatRuleValue('PRICE_MOVE', 0.031)).toBe('+3.10%')
    expect(formatRuleValue('PRICE_MOVE', -0.052)).toBe('-5.20%')
    expect(formatRuleThreshold('PRICE_MOVE', 0.03)).toBe('3%')
    expect(formatRuleValue('VOL_SPIKE', 95)).toBe('95 分位')
    expect(formatRuleThreshold('VOL_SPIKE', 90)).toBe('90 分位')
    expect(formatRuleValue('DRAWDOWN', -0.21)).toBe('-21.00%')
    expect(formatRuleThreshold('DRAWDOWN', -0.2)).toBe('20%')
    expect(formatRuleValue('STATE_SHIFT', 119)).toBeNull()
    expect(formatRuleValue('PRICE_MOVE', null)).toBeNull()
  })

  it('市场级事件的资产标签为「市场整体」并标记不可定位', () => {
    const record = toWorkspaceAlert(alert({ scope: 'MARKET', rule: 'STATE_SHIFT', level: 'high' }))
    expect(record.assetLabel).toBe('市场整体')
    expect(record.isMarket).toBe(true)
    expect(record.levelLabel).toBe('高风险')
  })
})

describe('sortWorkspaceAlerts', () => {
  it('风险级别优先，其次日期倒序，最后按 id 稳定排序', () => {
    const list = sortWorkspaceAlerts([
      workspaceAlert({ id: 'db:1', level: 'warning', date: '2026-04-22' }),
      workspaceAlert({ id: 'db:2', level: 'high', date: '2026-04-20' }),
      workspaceAlert({ id: 'db:3', level: 'warning', date: '2026-04-21' }),
    ])
    expect(list.map((item) => item.id)).toEqual(['db:2', 'db:1', 'db:3'])
  })
})

describe('mergeAlertSources 归并去重', () => {
  it('落库 PRICE_MOVE 覆盖同资产同日的 WebSocket 价格异动', () => {
    const records = mergeAlertSources({
      pipeline: [alert()],
      socket: [
        { name: '沪深300', level: 'warning', change_pct: 3.1, threshold: 3, message: '价格异动' },
      ],
      quotes: {
        沪深300: {
          name: '沪深300',
          category: 'A股指数',
          date: '2026-04-20',
          value: 4000,
          change: 120,
          change_pct: 3.1,
        },
      },
      riskEvents: [],
    })
    expect(records).toHaveLength(1)
    expect(records[0].id).toBe('db:1')
    expect(records[0].source).toBe('backend')
  })

  it('未被落库覆盖的 WebSocket 异动与本地波动率事件仍保留', () => {
    const records = mergeAlertSources({
      pipeline: [],
      socket: [
        { name: '中证500', level: 'warning', change_pct: -3.2, threshold: 3, message: '价格异动' },
      ],
      quotes: {
        中证500: {
          name: '中证500',
          category: 'A股指数',
          date: '2026-04-21',
          value: 6000,
          change: -200,
          change_pct: -3.2,
        },
      },
      riskEvents: [riskEvent()],
    })
    expect(records.map((record) => record.id)).toEqual([
      'risk:沪深300-2026-04-10-2026-04-12',
      'price:中证500:2026-04-21',
    ])
  })

  it('落库 VOL_SPIKE 覆盖同一资产、同一事件区间内的本地波动率事件', () => {
    const records = mergeAlertSources({
      pipeline: [
        alert({
          id: 9,
          rule: 'VOL_SPIKE',
          level: 'high',
          trade_date: '2026-04-11',
          value: 97,
          threshold: 90,
        }),
      ],
      socket: [],
      quotes: {},
      riskEvents: [riskEvent(), riskEvent({ id: 'other', asset: '中证500' })],
    })
    expect(records.map((record) => record.assetName)).toEqual(['沪深300', '中证500'])
    expect(records.filter((record) => record.source === 'risk')).toHaveLength(1)
  })

  it('落库重复业务键只保留一条', () => {
    const records = mergeAlertSources({
      pipeline: [alert({ id: 1 }), alert({ id: 2 })],
      socket: [],
      quotes: {},
      riskEvents: [],
    })
    expect(records).toHaveLength(1)
  })
})

describe('summarizeRange', () => {
  it('区间摘要与服务端聚合口径一致，基准不足时不展示变化', () => {
    const highlights = summarizeRange(
      {
        high: 2,
        warning: 3,
        assets: 2,
        days: 2,
        by_rule: { VOL_SPIKE: 3, PRICE_MOVE: 2 },
        top_assets: [{ asset: '沪深300', count: 4, high: 2, latest_date: '2026-04-21' }],
        peak_date: '2026-04-21',
        peak_count: 4,
        previous_total: null,
      },
      5,
    )
    expect(highlights.average).toBe(2.5)
    expect(highlights.topRule).toEqual({ rule: 'VOL_SPIKE', label: '波动率抬升', count: 3 })
    expect(highlights.topAsset).toEqual({ asset: '沪深300', count: 4 })
    expect(highlights.previousDelta).toBeNull()
    expect(highlights.previousDeltaPct).toBeNull()
  })

  it('有可靠基准时计算条数与百分比变化', () => {
    const highlights = summarizeRange(
      {
        high: 1,
        warning: 4,
        assets: 1,
        days: 5,
        by_rule: { PRICE_MOVE: 5 },
        top_assets: [],
        peak_date: '2026-04-21',
        peak_count: 3,
        previous_total: 4,
      },
      6,
    )
    expect(highlights.previousDelta).toBe(2)
    expect(highlights.previousDeltaPct).toBe(50)
    expect(highlights.average).toBeCloseTo(1.2)
  })

  it('空摘要返回空指标', () => {
    const highlights = summarizeRange(null, 0)
    expect(highlights.average).toBeNull()
    expect(highlights.topRule).toBeNull()
  })
})

describe('quickTradingRange', () => {
  const dates = ['2026-04-24', '2026-04-23', '2026-04-22', '2026-04-21', '2026-04-20']

  it('按最近 N 个有数据的交易日取起止', () => {
    expect(quickTradingRange(dates, 3)).toEqual({ from: '2026-04-22', to: '2026-04-24' })
    expect(quickTradingRange(dates, 30)).toEqual({ from: '2026-04-20', to: '2026-04-24' })
    expect(quickTradingRange([], 7)).toBeNull()
  })
})
