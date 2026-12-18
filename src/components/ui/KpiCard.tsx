import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Link } from 'react-router'
import { cn } from '@/lib/cn'

interface KpiCardProps {
  label: string
  value: ReactNode
  icon: LucideIcon
  /** Drill-down route. Every KPI should lead to the records behind it. */
  to?: string
  /** One short line on what makes up the number, e.g. "2 critical · 1 overdue". */
  detail?: ReactNode
  /** Marks the card as needing action now: the icon turns red. The gradient stays. */
  alert?: boolean
  className?: string
}

/** Cyan-gradient headline metric card (Harmony Connect style). */
export function KpiCard({ label, value, icon: Icon, to, detail, alert, className }: KpiCardProps) {
  const body = (
    <>
      <span className="flex items-center gap-2">
        <span
          className={cn(
            'flex size-6 shrink-0 items-center justify-center rounded-full text-kpi-icon-fg',
            alert ? 'bg-danger-ink' : 'bg-kpi-icon',
          )}
        >
          <Icon className="size-3.5" strokeWidth={2.25} aria-hidden />
        </span>
        <span className="min-w-0 truncate text-xs font-medium text-fg">{label}</span>
      </span>
      <span className="mt-2 flex items-baseline gap-2">
        <span className="text-[28px] font-semibold leading-none tracking-tight tabular-nums text-fg">{value}</span>
        {detail && <span className="min-w-0 truncate text-2xs font-medium text-fg">{detail}</span>}
      </span>
    </>
  )
  const classes = cn(
    'bg-kpi block min-h-[86px] rounded-lg px-3 pb-3 pt-2.5 shadow-card transition-shadow',
    to && 'hover:shadow-pop focus-visible:shadow-pop',
    className,
  )
  return to ? (
    <Link to={to} className={classes}>
      {body}
    </Link>
  ) : (
    <div className={classes}>{body}</div>
  )
}
