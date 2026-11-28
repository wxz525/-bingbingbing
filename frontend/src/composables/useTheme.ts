import { computed, ref } from 'vue'

export type ThemeName = 'white' | 'black'

const STORAGE_KEY = 'synapse-theme'

function readStoredTheme(): ThemeName {
  if (typeof window === 'undefined') {
    return 'white'
  }
  const stored = window.localStorage.getItem(STORAGE_KEY)
  if (stored === 'white' || stored === 'black') {
    return stored
  }
  if (typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'black' : 'white'
  }
  return 'white'
}

function applyTheme(theme: ThemeName): void {
  if (typeof document === 'undefined') {
    return
  }
  document.documentElement.dataset.theme = theme
}

const theme = ref<ThemeName>(readStoredTheme())
applyTheme(theme.value)

export function useTheme() {
  const isDark = computed(() => theme.value === 'black')

  function setTheme(next: ThemeName): void {
    theme.value = next
    applyTheme(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      /* 隐私模式下写入失败时仅保留当前会话状态 */
    }
  }

  function toggleTheme(): void {
    setTheme(theme.value === 'black' ? 'white' : 'black')
  }

  return { theme, isDark, setTheme, toggleTheme }
}
