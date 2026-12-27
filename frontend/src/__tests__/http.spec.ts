import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError, fetchJson } from '@/api/http'

function fakeResponse(status: number, body: string, headers: Record<string, string> = {}): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name: string) => headers[name] ?? headers[name.toLowerCase()] ?? null,
    },
    text: async () => body,
  } as unknown as Response
}

describe('fetchJson', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('遇到 429 限流时按 Retry-After 重试并返回结果', async () => {
    const stub = vi
      .fn()
      .mockResolvedValueOnce(
        fakeResponse(429, JSON.stringify({ code: 'RATE_LIMITED', message: '请求过于频繁' }), {
          'Retry-After': '0',
        }),
      )
      .mockResolvedValueOnce(fakeResponse(200, JSON.stringify({ ok: true })))
    vi.stubGlobal('fetch', stub)

    await expect(fetchJson('/api/v1/test')).resolves.toEqual({ ok: true })
    expect(stub).toHaveBeenCalledTimes(2)
  })

  it('重试次数用尽后抛出最后一次错误', async () => {
    const stub = vi.fn().mockResolvedValue(fakeResponse(503, JSON.stringify({ message: '服务暂不可用' })))
    vi.stubGlobal('fetch', stub)

    await expect(fetchJson('/api/v1/test')).rejects.toBeInstanceOf(ApiRequestError)
    expect(stub).toHaveBeenCalledTimes(3)
  })

  it('业务错误（4xx）不重试', async () => {
    const stub = vi
      .fn()
      .mockResolvedValue(fakeResponse(422, JSON.stringify({ code: 'INVALID_AS_OF', message: '时间格式错误' })))
    vi.stubGlobal('fetch', stub)

    await expect(fetchJson('/api/v1/test')).rejects.toMatchObject({ status: 422, code: 'INVALID_AS_OF' })
    expect(stub).toHaveBeenCalledTimes(1)
  })

  it('请求取消后不再发起请求', async () => {
    const stub = vi.fn().mockResolvedValue(fakeResponse(200, '{}'))
    vi.stubGlobal('fetch', stub)
    const controller = new AbortController()
    controller.abort()

    await expect(fetchJson('/api/v1/test', { signal: controller.signal })).rejects.toMatchObject({
      name: 'AbortError',
    })
    expect(stub).not.toHaveBeenCalled()
  })
})
