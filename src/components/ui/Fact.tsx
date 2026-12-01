import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** Label over value, for definition grids (<dl>) on detail pages. */
export function Fact({ label, children, mono }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-2xs text-fg-subtle">{label}</dt>
      <dd className={cn('break-words text-xs font-medium text-fg', mono && 'font-mono')}>{children}</dd>
    </div>
  )
}
