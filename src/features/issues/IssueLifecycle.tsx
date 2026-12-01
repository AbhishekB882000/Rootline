import { Check, RotateCcw } from 'lucide-react'
import type { IssueStatus } from '@/types'
import { ISSUE_LIFECYCLE } from '@/services'
import { ISSUE_STATUS } from '@/components/ui/badges'
import { cn } from '@/lib/cn'

/** Horizontal stepper: new → investigating → fix pending → fix available → verifying → closed. */
export function IssueLifecycle({ status }: { status: IssueStatus }) {
  // A reopened issue sits back at "investigating" on the main path.
  const effective = status === 'reopened' ? 'investigating' : status
  const currentIdx = ISSUE_LIFECYCLE.indexOf(effective)

  return (
    <div>
      <ol className="flex items-start" aria-label="Issue lifecycle">
        {ISSUE_LIFECYCLE.map((step, i) => {
          const done = i < currentIdx || status === 'closed'
          const current = i === currentIdx && status !== 'closed'
          return (
            <li key={step} className="relative flex flex-1 flex-col items-center text-center" aria-current={current ? 'step' : undefined}>
              {i > 0 && <span className={cn('absolute right-1/2 top-[11px] h-0.5 w-full', i <= currentIdx ? 'bg-accent' : 'bg-border')} aria-hidden />}
              <span
                className={cn(
                  'relative z-10 flex size-6 items-center justify-center rounded-full border-2 text-2xs font-semibold',
                  done && 'border-accent bg-accent text-accent-fg',
                  current && 'border-accent bg-surface text-accent-strong ring-4 ring-accent-soft',
                  !done && !current && 'border-border-strong bg-surface text-fg-subtle',
                )}
              >
                {done ? <Check className="size-3.5" strokeWidth={3} /> : i + 1}
              </span>
              <span className={cn('mt-1.5 text-2xs', current ? 'font-semibold text-fg' : done ? 'text-fg-muted' : 'text-fg-subtle')}>
                {ISSUE_STATUS[step].label}
              </span>
            </li>
          )
        })}
      </ol>
      {status === 'reopened' && (
        <p className="mt-2 flex items-center justify-center gap-1.5 text-2xs font-medium text-danger-ink">
          <RotateCcw className="size-3" aria-hidden />
          Reopened after failed verification — back in investigation
        </p>
      )}
    </div>
  )
}
