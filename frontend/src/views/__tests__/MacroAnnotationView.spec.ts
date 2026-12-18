import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import MacroAnnotationView from '@/views/MacroAnnotationView.vue'
import { ApiRequestError } from '@/api/http'

const mocks = vi.hoisted(() => ({
  getSpec: vi.fn(),
  getStats: vi.fn(),
  listEvents: vi.fn(),
  getEventDetail: vi.fn(),
  suggest: vi.fn(),
  saveAnnotation: vi.fn(),
  reviewAnnotation: vi.fn(),
  trainModel: vi.fn(),
  listModelRuns: vi.fn(),
  activateModel: vi.fn(),
  getActiveModel: vi.fn(),
  messageError: vi.fn(),
  messageSuccess: vi.fn(),
}))

vi.mock('@/api/annotation', () => ({
  getSpec: mocks.getSpec,
  getStats: mocks.getStats,
  listEvents: mocks.listEvents,
  getEventDetail: mocks.getEventDetail,
  suggest: mocks.suggest,
  saveAnnotation: mocks.saveAnnotation,
  reviewAnnotation: mocks.reviewAnnotation,
  trainModel: mocks.trainModel,
  listModelRuns: mocks.listModelRuns,
  activateModel: mocks.activateModel,
  getActiveModel: mocks.getActiveModel,
}))

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<typeof import('element-plus')>()
  return {
    ...actual,
    ElMessage: {
      success: mocks.messageSuccess,
      error: mocks.messageError,
      warning: vi.fn(),
      info: vi.fn(),
    },
  }
})

const SPEC = {
  spec_version: 'macro-annotation-v3',
  event_types: [{ value: 'economic_data', label: '经济数据' }],
  sentiments: [{ value: 'positive', label: '利好' }],
  macro_meanings: [{ value: 'inflation_up', label: '偏通胀' }],
  asset_classes: [{ value: 'equity', label: '股票' }],
  directions: [{ value: 'negative', label: '偏负面' }],
  confidences: [{ value: 'medium', label: '中' }],
  statuses: [{ value: 'draft', label: '待标注' }],
  horizons: [{ value: 'short', label: '短期' }],
  importances: [{ value: 'high', label: '高' }],
  score_min: -2,
  score_max: 2,
  score_meaning: {},
  horizon_definition: {},
  importance_definition: {},
  trainable_statuses: ['confirmed'],
  annotator_roles: ['analyst'],
  reviewer_roles: ['admin'],
  review_actions: ['confirm'],
  annotate_actions: ['save'],
  model_targets: [],
  confidence_source: 'similarity_margin',
}

function mountView() {
  return mount(MacroAnnotationView, { attachTo: document.body })
}

beforeEach(() => {
  vi.clearAllMocks()
  document.body.innerHTML = ''
  mocks.getStats.mockResolvedValue({
    total: 0, by_status: {}, by_event_type: {}, confirmed_count: 0,
    rejected_count: 0, trainable: 0,
  })
  mocks.listEvents.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 })
  mocks.listModelRuns.mockResolvedValue([])
  mocks.getActiveModel.mockResolvedValue(null)
})

describe('MacroAnnotationView 内部标注页', () => {
  it('页面明确标注为内部工具', async () => {
    mocks.getSpec.mockResolvedValue(SPEC)
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('[data-testid="internal-tool-badge"]').text()).toContain('内部工具')
    wrapper.unmount()
  })

  it('后端关闭内部工具时只显示提示且不请求事件列表', async () => {
    mocks.getSpec.mockRejectedValue(
      new ApiRequestError(404, 'INTERNAL_FEATURE_DISABLED', '内部标注工具未启用'),
    )
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('[data-testid="feature-disabled"]').text()).toContain('未启用')
    expect(mocks.listEvents).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('无数据时展示空状态而不是伪造标签', async () => {
    mocks.getSpec.mockResolvedValue(SPEC)
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无匹配的原文')
    wrapper.unmount()
  })

  it('列表接口失败时展示错误与重试入口', async () => {
    mocks.getSpec.mockResolvedValue(SPEC)
    mocks.listEvents.mockRejectedValueOnce(
      new ApiRequestError(403, 'FORBIDDEN', '当前账号无权访问标注数据'),
    )
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('当前账号无权访问标注数据')
    mocks.listEvents.mockResolvedValueOnce({ items: [], total: 0, limit: 50, offset: 0 })
    const retry = wrapper.findAll('button').find((item) => item.text().includes('重试'))
    expect(retry).toBeTruthy()
    await retry!.trigger('click')
    await flushPromises()
    expect(mocks.listEvents).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('打开事件详情后可保存草稿，保存结果由后端返回', async () => {
    mocks.getSpec.mockResolvedValue(SPEC)
    const eventItem = {
      event_id: 'news:evt-1',
      occur_date: '2024-01-02',
      occur_time: '09:00',
      occur_datetime: '2024-01-02 09:00:00',
      indicator_name: '中国12月CPI数据',
      home_country: 601,
      indicator_fact: 3.5,
      indicator_forecast: 3.0,
      indicator_former: 3.0,
      annotation_status: 'draft',
      event_type: null,
      importance: null,
      horizon: null,
      assignee: null,
      reviewer: null,
      version: null,
      has_label: false,
      period: '12月',
    }
    mocks.listEvents.mockResolvedValue({ items: [eventItem], total: 1, limit: 50, offset: 0 })
    mocks.getEventDetail.mockResolvedValue({
      event: {
        event_id: 'news:evt-1',
        source_type: 'news',
        source: '测试来源',
        raw_title: '中国12月CPI数据',
        raw_content: '真实新闻正文：12月CPI同比上涨3.5%。',
        indicator_name: '中国12月CPI数据',
        occur_date: '2024-01-02 00:00:00',
        occur_datetime: '2024-01-02 09:00:00',
        home_country: 601,
        indicator_fact: 3.5,
        indicator_forecast: 3.0,
        indicator_former: 3.0,
        fact_raw: '3.5%',
        forecast_raw: '3.0%',
        former_raw: '3.0%',
        period: '12月',
        release_at: '2024-01-02T09:00:00',
        event_at: null,
        ingested_at: null,
      },
      annotation: null,
      peers: [],
      predictions: [],
      history: [],
      agreement: null,
      allowed_actions: ['save', 'submit'],
      next_statuses: ['draft', 'submitted'],
    })
    mocks.saveAnnotation.mockResolvedValue({
      event_id: 'news:evt-1', version: 1, status: 'draft', spec_version: 'macro-annotation-v3',
      macro_meaning: [], asset_directions: {}, updated_at: '2024-01-02T10:00:00',
    })

    const wrapper = mountView()
    await flushPromises()

    const row = document.body.querySelector('.el-table__row') as HTMLElement | null
    expect(row).toBeTruthy()
    row!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(mocks.getEventDetail).toHaveBeenCalledWith('news:evt-1')
    const source = document.body.querySelector('[data-testid="event-source-text"]')
    expect(source?.textContent).toContain('中国12月CPI数据')
    expect(source?.textContent).toContain('真实新闻正文：12月CPI同比上涨3.5%。')
    expect(source?.textContent).toContain('宏观新闻原文')
    expect(source?.textContent).not.toContain('资金流')
    const saveButton = Array.from(document.body.querySelectorAll('button')).find(
      (button) => button.textContent?.includes('保存草稿'),
    )
    expect(saveButton).toBeTruthy()
    saveButton!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(mocks.saveAnnotation).toHaveBeenCalledTimes(1)
    const [eventId, params] = mocks.saveAnnotation.mock.calls[0]
    expect(eventId).toBe('news:evt-1')
    expect(params.action).toBe('save')
    expect(mocks.messageSuccess).toHaveBeenCalled()
    wrapper.unmount()
  })
})
