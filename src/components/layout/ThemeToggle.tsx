import { Monitor, Moon, Sun } from 'lucide-react'
import { useTheme } from '@/theme/useTheme'
import type { ThemePreference } from '@/theme/themeContext'

const next: Record<ThemePreference, ThemePreference> = { light: 'dark', dark: 'system', system: 'light' }
const icons = { light: Sun, dark: Moon, system: Monitor } as const

/** Cycles light → dark → system. Styled for the dark top bar. */
export function ThemeToggle() {
  const { preference, setPreference } = useTheme()
  const Icon = icons[preference]
  const label = `Theme: ${preference} (switch to ${next[preference]})`
  return (
    <button
      type="button"
      onClick={() => setPreference(next[preference])}
      aria-label={label}
      title={label}
      className="flex size-8 items-center justify-center rounded-md text-topbar-fg hover:bg-topbar-hover"
    >
      <Icon className="size-4" />
    </button>
  )
}
