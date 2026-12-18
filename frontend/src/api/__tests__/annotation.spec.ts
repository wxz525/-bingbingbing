import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  activateModel,
  getSpec,
  listEvents,
  reviewAnnotation,
  saveAnnotation,
} from '@/api/annotation'
import { ApiRequestError } from '@/api/http'

const LABEL = {
  event_type: 'economic_data',
  sentiment: 'negative',
  macro_meaning: ['inflation_up'],
  asset_directions: { equity: { direction: 'negative', score: -1 } },
  confidence: 'medium',
  rationale: 'CPI 高于预期，通胀上行',
  horizon: 'short',
  importance: 'high',
  period: null,
  release_at: null,
  event_at: null,
  ingested_at: null,
}

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    text: () => Promise.resolve(body === undefined ? '' : JSON.stringify(body)),
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('annotation api client', () => {
  it('加载标签规范使用内部规范接口', async () => {
    const fetchMock = mockFetch(200, { spec_version: 'macro-annotation-v3' })
    const spec = await getSpec()
    expect(spec.spec_version).toBe('macro-annotation-v3')
    expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/macro-annotation/spec')
  })

  it('保存草稿以 PUT 提交标签与乐观锁版本', async () => {
    const fetchMock = mockFetch(200, { status: 'draft', version: 2 })
    await saveAnnotation('evt-1', { label: LABEL, action: 'save', expected_version: 1, note: null })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain('/events/evt-1/annotation')
    expect(init.method).toBe('PUT')
    const body = JSON.parse(init.body as string)
    expect(body.action).toBe('save')
    expect(body.expected_version).toBe(1)
    expect(body.label.macro_meaning).toEqual(['inflation_up'])
  })

  it('提交复核与复核确认走 submit / review 动作', async () => {
    mockFetch(200, { status: 'submitted', version: 2 })
    await saveAnnotation('evt-1', { label: LABEL, action: 'submit', expected_version: 1 })
    mockFetch(200, { status: 'confirmed', version: 3 })
    await reviewAnnotation('evt-1', {
      label: LABEL, action: 'confirm', expected_version: 2, note: '复核通过',
    })
    const [, init] = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0]
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body as string).action).toBe('confirm')
  })

  it('列表筛选参数拼接到查询串', async () => {
    const fetchMock = mockFetch(200, { items: [], total: 0, limit: 50, offset: 0 })
    await listEvents({ status: 'submitted', keyword: 'CPI', has_label: true, limit: 50 })
    const url = fetchMock.mock.calls[0][0] as string
    expect(url).toContain('status=submitted')
    expect(url).toContain('keyword=CPI')
    expect(url).toContain('has_label=true')
  })

  it('后端关闭内部工具时抛出 INTERNAL_FEATURE_DISABLED 错误码', async () => {
    mockFetch(404, { code: 'INTERNAL_FEATURE_DISABLED', message: '内部标注工具未启用' })
    await expect(getSpec()).rejects.toMatchObject({
      status: 404,
      code: 'INTERNAL_FEATURE_DISABLED',
    })
  })

  it('网络异常返回 NETWORK_ERROR 而不是静默成功', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const error = await getSpec().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiRequestError)
    expect((error as ApiRequestError).code).toBe('NETWORK_ERROR')
  })

  it('启用模型使用 admin 接口', async () => {
    const fetchMock = mockFetch(200, { model_version: 'mtl-1', is_active: true })
    await activateModel('mtl-1')
    expect(fetchMock.mock.calls[0][0]).toContain('/models/mtl-1/activate')
    expect(fetchMock.mock.calls[0][1].method).toBe('POST')
  })
})
