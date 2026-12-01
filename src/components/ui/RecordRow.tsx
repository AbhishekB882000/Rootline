import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { cn } from '@/lib/cn'

interface RecordRowProps {
  to: string
  recordKey: string
  title: string
  /** Second line under the title (resume note, reason, waiting-on). */
  detail?: ReactNode
  /** Right-aligned badges / meta. */
  aside?: ReactNode
  className?: string
}

/** Compact clickable list row used by dashboard widgets and linked-record lists. */
export function RecordRow({ to, recordKey, title, detail, aside, className }: RecordRowProps) {
  return (
    <li className={cn('border-b border-border last:border-b-0', className)}>
      <Link to={to} className="group flex items-start gap-3 px-1 py-2 hover:bg-surface-2">
        <span className="mt-px w-16 shrink-0 font-mono text-2xs font-semibold text-accent-strong">{recordKey}</span>
        <span className="min-w-0 flex-1">
          {/* Phones wrap the title: next to the key and badges one line leaves only a few words. */}
          <span className="block text-xs font-medium text-fg group-hover:text-accent-strong sm:truncate">{title}</span>
          {detail && <span className="mt-0.5 block text-2xs text-fg-muted">{detail}</span>}
        </span>
        {aside && <span className="flex shrink-0 flex-wrap items-center justify-end gap-1">{aside}</span>}
      </Link>
    </li>
  )
}
