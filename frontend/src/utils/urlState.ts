/**
 * 无 vue-router：用 History API 把筛选状态写入 URL query，支持分享链接与前进/后退。
 * 只改动传入的键，其余查询参数保持不变。
 */

export function readUrlQuery(): URLSearchParams {
  if (typeof window === 'undefined') {
    return new URLSearchParams()
  }
  return new URLSearchParams(window.location.search)
}

export function writeUrlQuery(
  patch: Record<string, string | null | undefined>,
  mode: 'push' | 'replace' = 'replace',
): void {
  if (typeof window === 'undefined') {
    return
  }
  const params = new URLSearchParams(window.location.search)
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === undefined || value === '') {
      params.delete(key)
    } else {
      params.set(key, value)
    }
  }
  const search = params.toString()
  const url = `${window.location.pathname}${search ? `?${search}` : ''}${window.location.hash}`
  const state = { ...(window.history.state ?? {}) }
  if (mode === 'push') {
    window.history.pushState(state, '', url)
  } else {
    window.history.replaceState(state, '', url)
  }
}
