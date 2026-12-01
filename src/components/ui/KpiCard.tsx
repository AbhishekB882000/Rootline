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
  className?: string
}

/** Cyan-gradient headline metric card (Harmony Connect style). */
export function KpiCard({ label, value, icon: Icon, to, className }: KpiCardProps) {
  const body = (
    <>
      <span className="flex size-6 items-center justify-center rounded-full bg-kpi-icon text-white">
        <Icon className="size-3.5" strokeWidth={2.25} aria-hidden />
      </span>
      <span className="mt-1.5 block text-xs font-medium text-fg">{label}</span>
      <span className="mt-1 block text-center text-[28px] font-medium leading-none tabular-nums text-fg">{value}</span>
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
