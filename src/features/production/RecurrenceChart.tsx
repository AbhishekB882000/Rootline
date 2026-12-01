import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps, type TooltipValueType } from 'recharts'
import type { ProductionCase } from '@/types'
import { formatDate } from '@/lib/format'

function ChartTooltip({ active, payload, label }: TooltipContentProps<TooltipValueType, string | number>) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-md border border-border bg-surface px-2.5 py-2 text-2xs shadow-pop">
      <p className="font-semibold text-fg">Week of {label}</p>
      <p className="text-fg-muted">
        Failures <span className="ml-2 font-semibold tabular-nums text-fg">{Number(payload[0].value)}</span>
      </p>
    </div>
  )
}

/** Failures per week, oldest first. One series, so the panel title names it and there is no legend. */
export function RecurrenceChart({ recurrence }: { recurrence: ProductionCase['recurrence'] }) {
  const rows = recurrence.map((w) => ({ week: formatDate(w.weekOf), count: w.count }))
  return (
    <>
      <div className="h-44" aria-hidden>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 16, right: 4, bottom: 0, left: -22 }} barCategoryGap="30%">
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            <XAxis dataKey="week" tickLine={false} axisLine={{ stroke: 'var(--border-strong)' }} tick={{ fill: 'var(--fg-muted)', fontSize: 11 }} />
            <YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--fg-subtle)', fontSize: 11 }} allowDecimals={false} />
            <Tooltip content={ChartTooltip} cursor={{ fill: 'var(--surface-2)' }} />
            <Bar
              dataKey="count"
              fill="var(--chart-1)"
              radius={[4, 4, 0, 0]}
              maxBarSize={40}
              isAnimationActive={false}
              label={{ position: 'top', fill: 'var(--fg-muted)', fontSize: 11 }}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <table className="sr-only">
        <caption>Failures per week</caption>
        <thead>
          <tr>
            <th>Week of</th>
            <th>Failures</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.week}>
              <td>{r.week}</td>
              <td>{r.count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

/** Tiny inline trend for list rows: last weeks as bars, latest emphasised. */
export function RecurrenceSpark({ recurrence }: { recurrence: ProductionCase['recurrence'] }) {
  const max = Math.max(1, ...recurrence.map((w) => w.count))
  const label = recurrence.map((w) => w.count).join(', ')
  return (
    <span className="inline-flex h-5 items-end gap-0.5" role="img" aria-label={`Failures per week: ${label}`} title={`Failures per week: ${label}`}>
      {recurrence.map((w, i) => (
        <span
          key={w.weekOf}
          className="w-1.5 rounded-t-sm"
          style={{
            height: `${Math.max(8, (w.count / max) * 100)}%`,
            background: i === recurrence.length - 1 ? 'var(--chart-1)' : 'var(--border-strong)',
          }}
        />
      ))}
    </span>
  )
}
