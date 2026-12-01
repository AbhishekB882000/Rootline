/** Semantic colour tones shared by stat tiles, badges and severity tiles. */
export type Tone = 'accent' | 'danger' | 'major' | 'warning' | 'success' | 'info' | 'violet' | 'neutral'

export const toneText: Record<Tone, string> = {
  accent: 'text-accent-strong',
  danger: 'text-danger-ink',
  major: 'text-major-ink',
  warning: 'text-warning-ink',
  success: 'text-success-ink',
  info: 'text-info-ink',
  violet: 'text-violet-ink',
  neutral: 'text-fg',
}

export const toneBorder: Record<Tone, string> = {
  accent: 'border-t-accent',
  danger: 'border-t-danger',
  major: 'border-t-major',
  warning: 'border-t-warning',
  success: 'border-t-success',
  info: 'border-t-info',
  violet: 'border-t-violet',
  neutral: 'border-t-fg-muted',
}

export const toneSoft: Record<Tone, string> = {
  accent: 'bg-accent-soft text-accent-strong',
  danger: 'bg-danger-soft text-danger-ink',
  major: 'bg-major-soft text-major-ink',
  warning: 'bg-warning-soft text-warning-ink',
  success: 'bg-success-soft text-success-ink',
  info: 'bg-info-soft text-info-ink',
  violet: 'bg-violet-soft text-violet-ink',
  neutral: 'bg-neutral-soft text-neutral-ink',
}
