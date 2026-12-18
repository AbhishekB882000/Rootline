import { Link, useNavigate } from 'react-router'
import { ExternalLink, FilterX, Plus } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import type { ProductionCaseStatus, Severity } from '@/types'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { SearchInput } from '@/components/ui/SearchInput'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { PRODUCTION_STATUS, SEVERITY, optionsFrom } from '@/components/ui/badges'
import { percent, relativeTime } from '@/lib/format'
import { useUrlParams } from '@/lib/useUrlParams'
import { cn } from '@/lib/cn'
import { useProductionCases } from './hooks'
import { RecurrenceSpark } from './RecurrenceChart'

const PAGE_SIZE = 25

/** Production cases (line failures, recurrence, corrective action). Their bugs live in Issues under the Production lens. */
export function ProductionList({ onCreate }: { onCreate: () => void }) {
  const navigate = useNavigate()
  const { get, list, page, set, clear } = useUrlParams()
  const statuses = list<ProductionCaseStatus>('status')
  const severities = list<Severity>('severity')
  const includeClosed = get('closed') === '1'
  const search = get('q')
  const { data, isPending, isFetching } = useProductionCases({
    search: search || undefined,
    status: statuses,
    severity: severities,
    openOnly: !includeClosed && !statuses.includes('closed'),
    offset: (page - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  })
  const filtered = Boolean(search || statuses.length || severities.length || includeClosed)

  return (
    <>
      <PageHeader
        title="Production Support"
        meta="End-of-line failures, recurrence and corrective actions"
        actions={
          <>
            <Link to="/issues?source=production" className="flex items-center gap-1 text-xs font-medium text-accent-strong hover:underline">
              Production issues
              <ExternalLink className="size-3.5" aria-hidden />
            </Link>
            <Button variant="primary" size="sm" onClick={onCreate}>
              <Plus className="size-3.5" aria-hidden />
              New Production Case
            </Button>
          </>
        }
      />
      <Panel bodyClassName="p-0">
        <div className="flex flex-wrap items-center gap-2 px-3 pt-3">
          <SearchInput value={search} onChange={(q) => set({ q })} placeholder="Search key, title, line, station, batch, model…" className="w-full sm:w-72" />
          <MultiSelect label="Status" options={optionsFrom(PRODUCTION_STATUS)} value={statuses} onChange={(v) => set({ status: v })} />
          <MultiSelect label="Severity" options={optionsFrom(SEVERITY)} value={severities} onChange={(v) => set({ severity: v })} />
          <label className="flex items-center gap-1.5 text-xs text-fg-muted">
            <input type="checkbox" checked={includeClosed} onChange={(e) => set({ closed: e.target.checked ? '1' : '' })} className="accent-[var(--accent)]" />
            Include closed
          </label>
          {filtered && (
            <button type="button" onClick={() => clear()} className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline">
              <FilterX className="size-3.5" aria-hidden />
              Clear
            </button>
          )}
        </div>
        <div className={cn('mt-2 overflow-x-auto', isFetching && !isPending && 'opacity-70')}>
          <table className="w-full min-w-[900px] text-left text-xs">
            <thead>
              <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
                <th className="w-24 py-2 pl-3 font-medium">Key</th>
                <th className="py-2 font-medium">Failure</th>
                <th className="w-40 py-2 font-medium">Line · Station</th>
                <th className="w-28 py-2 font-medium">Fail rate</th>
                <th className="w-24 py-2 font-medium">Trend (wk)</th>
                <th className="w-24 py-2 font-medium">Severity</th>
                <th className="w-32 py-2 font-medium">Status</th>
                <th className="w-20 py-2 pr-3 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody>
              {isPending && (
                <tr>
                  <td colSpan={8} className="p-3">
                    <div className="h-16 animate-pulse rounded bg-surface-2" />
                  </td>
                </tr>
              )}
              {data?.items.map((c) => (
                <tr key={c.id} onClick={() => navigate(`/production/${c.id}`)} className="cursor-pointer border-b border-border hover:bg-surface-2">
                  <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                    <Link to={`/production/${c.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                      {c.key}
                    </Link>
                  </td>
                  <td className="py-2 pr-2">
                    <span className="font-medium text-fg">{c.title}</span>
                    <span className="block text-2xs text-fg-subtle">
                      {c.chargerModel} · FW {c.firmwareVersion} · batch {c.batch}
                    </span>
                  </td>
                  <td className="py-2 text-2xs text-fg-muted">
                    {c.line} · {c.station}
                  </td>
                  <td className="py-2 text-2xs">
                    <span className="font-semibold tabular-nums text-fg">{percent(c.failedUnits / c.testedUnits)}</span>
                    <span className="block text-fg-subtle">
                      {c.failedUnits}/{c.testedUnits} units
                    </span>
                  </td>
                  <td className="py-2">
                    <RecurrenceSpark recurrence={c.recurrence} />
                  </td>
                  <td className="py-2">
                    <SpecBadge spec={SEVERITY[c.severity]} />
                  </td>
                  <td className="py-2">
                    <SpecBadge spec={PRODUCTION_STATUS[c.status]} />
                  </td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle">{relativeTime(c.updatedAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data?.items.length === 0 && (
            <div className="py-6">
              <EmptyState message="No production cases match these filters." icon={FilterX} />
            </div>
          )}
        </div>
        {data && data.total > 0 && (
          <div className="px-3 pb-2">
            <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(p) => set({ page: String(p) })} />
          </div>
        )}
      </Panel>
    </>
  )
}
