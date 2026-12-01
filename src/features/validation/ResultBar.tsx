import type { ExecutionResult } from '@/types'
import { EXECUTION_RESULT } from '@/components/ui/badges'
import { cn } from '@/lib/cn'

const ORDER: ExecutionResult[] = ['pass', 'fail', 'blocked', 'not_executed']

const fill: Record<ExecutionResult, string> = {
  pass: 'bg-success',
  fail: 'bg-danger',
  blocked: 'bg-major',
  not_executed: 'bg-surface-3',
}

interface ResultBarProps {
  counts: Record<ExecutionResult, number>
  showLegend?: boolean
  className?: string
}

/** Stacked bar of latest results per case. Status colours carry a text legend, never colour alone. */
export function ResultBar({ counts, showLegend = true, className }: ResultBarProps) {
  const total = ORDER.reduce((n, r) => n + counts[r], 0)
  const label = ORDER.map((r) => `${counts[r]} ${EXECUTION_RESULT[r].label.toLowerCase()}`).join(', ')
  return (
    <div className={className}>
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={label}>
        {total === 0 ? (
          <span className="flex-1 bg-surface-3" />
        ) : (
          ORDER.filter((r) => counts[r] > 0).map((r) => (
            <span key={r} className={cn('h-full first:rounded-l-full last:rounded-r-full', fill[r])} style={{ width: `${(counts[r] / total) * 100}%` }} title={`${EXECUTION_RESULT[r].label}: ${counts[r]}`} />
          ))
        )}
      </div>
      {showLegend && (
        <ul className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-fg-muted">
          {ORDER.map((r) => (
            <li key={r} className="flex items-center gap-1">
              <span className={cn('size-2 rounded-full', fill[r], r === 'not_executed' && 'border border-border-strong')} aria-hidden />
              {EXECUTION_RESULT[r].label} <span className="font-semibold tabular-nums text-fg">{counts[r]}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
