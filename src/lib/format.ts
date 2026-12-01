const DAY_MS = 86_400_000

function startOfDay(d: Date): number {
  const x = new Date(d)
  x.setHours(0, 0, 0, 0)
  return x.getTime()
}

/** "just now", "25 min ago", "3 h ago", "yesterday", "4 d ago", then a date. */
export function relativeTime(iso: string, now = new Date()): string {
  const diff = now.getTime() - new Date(iso).getTime()
  const min = Math.round(diff / 60_000)
  if (min < 1) return 'just now'
  if (min < 60) return `${min} min ago`
  const h = Math.round(min / 60)
  if (h < 24) return `${h} h ago`
  const days = Math.round((startOfDay(now) - startOfDay(new Date(iso))) / DAY_MS)
  if (days === 1) return 'yesterday'
  if (days < 7) return `${days} d ago`
  return formatDate(iso)
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function weekdayShort(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { weekday: 'short' })
}

export type DueState = 'overdue' | 'today' | 'soon' | 'later'

/** Human due-date label plus an urgency state for colouring. */
export function dueLabel(iso: string, now = new Date()): { text: string; state: DueState } {
  const days = Math.round((startOfDay(new Date(iso)) - startOfDay(now)) / DAY_MS)
  if (days < 0) return { text: `${-days} d overdue`, state: 'overdue' }
  if (days === 0) return { text: 'Due today', state: 'today' }
  if (days === 1) return { text: 'Due tomorrow', state: 'soon' }
  return { text: `Due in ${days} d`, state: days <= 3 ? 'soon' : 'later' }
}

/** Due dates are end of working day (18:00 local). */
export function at18(d: Date): string {
  d.setHours(18, 0, 0, 0)
  return d.toISOString()
}

/** `<input type="date">` value (local) ↔ ISO due date at 18:00 local. */
export function toDateInput(iso?: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function fromDateInput(value: string): string | undefined {
  if (!value) return undefined
  const [y, m, d] = value.split('-').map(Number)
  return at18(new Date(y, m - 1, d))
}

export function hours(n: number): string {
  return `${Number.isInteger(n) ? n : n.toFixed(1)} h`
}

export function percent(fraction: number): string {
  return `${Math.round(fraction * 100)}%`
}
