import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipContentProps,
  type TooltipValueType,
} from 'recharts'
import type { DashboardData } from '@/services'
import { hours, weekdayShort } from '@/lib/format'

type WorkloadData = DashboardData['workload']

const SERIES = [
  { key: 'planned', label: 'Planned', color: 'var(--chart-1)' },
  { key: 'unplanned', label: 'Unplanned', color: 'var(--chart-2)' },
] as const

function ChartTooltip({ active, payload, label }: TooltipContentProps<TooltipValueType, string | number>) {
  if (!active || !payload?.length) return null
  const total = payload.reduce((n, p) => n + (Number(p.value) || 0), 0)
  return (
    <div className="rounded-md border border-border bg-surface px-2.5 py-2 text-2xs shadow-pop">
      <p className="mb-1 font-semibold text-fg">{label}</p>
      {SERIES.map((s) => {
        const v = Number(payload.find((p) => p.dataKey === s.key)?.value ?? 0)
        return (
          <p key={s.key} className="flex items-center gap-1.5 text-fg-muted">
            <span className="size-2 rounded-sm" style={{ background: s.color }} aria-hidden />
            {s.label}
            <span className="ml-auto pl-3 font-semibold tabular-nums text-fg">{hours(v)}</span>
          </p>
        )
      })}
      <p className="mt-1 border-t border-border pt-1 text-fg-muted">
        Total <span className="float-right font-semibold tabular-nums text-fg">{hours(total)}</span>
      </p>
    </div>
  )
}

/** Legend with weekly totals; doubles as the direct label for both series. */
export function WorkloadLegend({ data }: { data: WorkloadData }) {
  const totals = { planned: data.plannedHours, unplanned: data.unplannedHours }
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-fg-muted">
      {SERIES.map((s) => (
        <span key={s.key} className="flex items-center gap-1.5 whitespace-nowrap">
          <span className="size-2.5 rounded-sm" style={{ background: s.color }} aria-hidden />
          {s.label} <span className="font-semibold tabular-nums text-fg">{hours(totals[s.key])}</span>
        </span>
      ))}
    </div>
  )
}

/** Stacked daily hours, planned vs unplanned, over the last 7 days. */
export function WorkloadChart({ data }: { data: WorkloadData }) {
  const rows = data.days.map((d) => ({ ...d, day: weekdayShort(d.date) }))
  return (
    <>
      <div className="h-52" aria-hidden>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -18 }} barCategoryGap="28%">
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            <XAxis dataKey="day" tickLine={false} axisLine={{ stroke: 'var(--border-strong)' }} tick={{ fill: 'var(--fg-muted)', fontSize: 11 }} />
            <YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--fg-subtle)', fontSize: 11 }} allowDecimals={false} unit="h" />
            <Tooltip content={ChartTooltip} cursor={{ fill: 'var(--surface-2)' }} />
            {/* No grow-in animation: the dashboard auto-refreshes and replaying it would be noise. */}
            <Bar dataKey="planned" stackId="h" fill={SERIES[0].color} stroke="var(--surface)" strokeWidth={2} maxBarSize={36} isAnimationActive={false} />
            <Bar
              dataKey="unplanned"
              stackId="h"
              fill={SERIES[1].color}
              stroke="var(--surface)"
              strokeWidth={2}
              maxBarSize={36}
              radius={[4, 4, 0, 0]}
              isAnimationActive={false}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
      {/* Table view for screen readers. */}
      <table className="sr-only">
        <caption>Hours logged per day, planned vs unplanned</caption>
        <thead>
          <tr>
            <th>Day</th>
            <th>Planned</th>
            <th>Unplanned</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.date}>
              <td>{r.day}</td>
              <td>{hours(r.planned)}</td>
              <td>{hours(r.unplanned)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
