import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { toneText, type Tone } from './tone'

interface StatTileProps {
  label: string
  value: ReactNode
  tone?: Tone
  className?: string
}

/**
 * Bordered box with a coloured number over a small label (Overview grid tiles).
 * A zero is shown in grey: a red "0 failed" reads as an alarm when nothing is wrong.
 */
export function StatTile({ label, value, tone = 'accent', className }: StatTileProps) {
  return (
    <div className={cn('flex flex-col items-center justify-center rounded-md border border-border-strong px-2 py-2', className)}>
      <span className={cn('text-base font-semibold leading-tight tabular-nums', value === 0 ? 'text-fg-subtle' : toneText[tone])}>{value}</span>
      <span className="mt-0.5 text-center text-2xs text-fg-muted">{label}</span>
    </div>
  )
}
