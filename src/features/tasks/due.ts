import { at18, type DueState } from '@/lib/format'

export { fromDateInput, toDateInput } from '@/lib/format'

export const dueTone: Record<DueState, string> = {
  overdue: 'text-danger-ink font-semibold',
  today: 'text-major-ink font-semibold',
  soon: 'text-fg',
  later: 'text-fg-subtle',
}

export type DuePreset = 'today' | 'tomorrow' | 'week' | 'next_week' | 'none'

export const DUE_PRESETS: { value: DuePreset; label: string }[] = [
  { value: 'today', label: 'Due today' },
  { value: 'tomorrow', label: 'Due tomorrow' },
  { value: 'week', label: 'Due this Friday' },
  { value: 'next_week', label: 'Due next week' },
  { value: 'none', label: 'No due date' },
]

export function resolveDue(preset: DuePreset, now = new Date()): string | undefined {
  const d = new Date(now)
  switch (preset) {
    case 'today':
      return at18(d)
    case 'tomorrow':
      d.setDate(d.getDate() + 1)
      return at18(d)
    case 'week': {
      // Next Friday; from Friday–Sunday that means the following week's Friday.
      const day = d.getDay()
      d.setDate(d.getDate() + (day < 5 ? 5 - day : 12 - day))
      return at18(d)
    }
    case 'next_week':
      d.setDate(d.getDate() + ((8 - d.getDay()) % 7 || 7))
      return at18(d)
    case 'none':
      return undefined
  }
}
