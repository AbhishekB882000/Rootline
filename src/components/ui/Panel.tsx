import type { ReactNode } from 'react'
import { Info } from 'lucide-react'
import { cn } from '@/lib/cn'

interface PanelProps {
  title?: string
  /** Shown as a tooltip on the info icon next to the title. */
  info?: string
  /** Right side of the panel header (selects, filter buttons, links). */
  actions?: ReactNode
  className?: string
  bodyClassName?: string
  children: ReactNode
}

/** White bordered card with a compact title row. The standard container for dashboard widgets. */
export function Panel({ title, info, actions, className, bodyClassName, children }: PanelProps) {
  return (
    // min-w-0: as a grid/flex item a panel must be allowed to shrink below its content's
    // natural width, or a wide table or badge row pushes it past the screen on mobile.
    <section className={cn('flex min-w-0 flex-col rounded-md border border-border bg-surface shadow-card', className)}>
      {(title || actions) && (
        <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-2 gap-y-1 px-3 pt-2">
          {title && (
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
              {title}
              {info && (
                <span title={info} className="text-fg-subtle">
                  <Info className="size-3.5" aria-label={info} />
                </span>
              )}
            </h2>
          )}
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={cn('flex-1 p-3', bodyClassName)}>{children}</div>
    </section>
  )
}
