import { afterEach, describe, expect, it, vi } from 'vitest'

import { isInternalAnnotationEnabled } from '@/config/internalTools'

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('isInternalAnnotationEnabled', () => {
  it('未配置时默认关闭（客户版）', () => {
    vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', '')
    expect(isInternalAnnotationEnabled()).toBe(false)
  })

  it('显式设置为 true 时才启用内部标注', () => {
    vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', 'true')
    expect(isInternalAnnotationEnabled()).toBe(true)
  })

  it('其它取值（如 false / 1 / yes）一律视为关闭', () => {
    for (const value of ['false', '1', 'yes', 'TRUE ']) {
      vi.stubEnv('VITE_INTERNAL_ANNOTATION_ENABLED', value)
      expect(isInternalAnnotationEnabled()).toBe(value === 'TRUE ')
    }
  })
})
