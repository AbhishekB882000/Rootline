import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { toneBorder, toneText, type Tone } from './tone'

interface SeverityTileProps {
  label: string
  value: ReactNode
  tone: Tone
  className?: string
}

/** Count tile with a coloured top rule, e.g. Total / Critical / Major / Minor. */
export function SeverityTile({ label, value, tone, className }: SeverityTileProps) {
  return (
    <div className={cn('rounded-sm border border-border border-t-2 bg-surface px-2.5 pb-2 pt-1.5', toneBorder[tone], className)}>
      <span className={cn('block text-xs', tone === 'neutral' ? 'text-fg-muted' : toneText[tone])}>{label}</span>
      <span className="mt-1 block text-center text-base font-semibold tabular-nums text-fg">{value}</span>
    </div>
  )
}
