import { Link, useNavigate } from 'react-router'
import { ExternalLink, FilterX, MapPin, Plus } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import type { FieldCaseStatus, Severity } from '@/types'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { SearchInput } from '@/components/ui/SearchInput'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { FIELD_STATUS, SEVERITY, optionsFrom } from '@/components/ui/badges'
import { relativeTime } from '@/lib/format'
import { useUrlParams } from '@/lib/useUrlParams'
import { cn } from '@/lib/cn'
import { useFieldCases } from './hooks'

const PAGE_SIZE = 25

/** Site investigations. The bugs they uncover live in Issues under the Field lens. */
export function FieldList({ onCreate }: { onCreate: () => void }) {
  const navigate = useNavigate()
  const { get, list, page, set, clear } = useUrlParams()
  const statuses = list<FieldCaseStatus>('status')
  const severities = list<Severity>('severity')
  const includeResolved = get('resolved') === '1'
  const search = get('q')
  const { data, isPending, isFetching } = useFieldCases({
    search: search || undefined,
    status: statuses,
    severity: severities,
    openOnly: !includeResolved && !statuses.includes('resolved'),
    offset: (page - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  })
  const filtered = Boolean(search || statuses.length || severities.length || includeResolved)

  return (
    <>
      <PageHeader
        title="Field Issues"
        meta="Site investigations: conditions, logs, observations and pending actions"
        actions={
          <>
            <Link to="/issues?source=field" className="flex items-center gap-1 text-xs font-medium text-accent-strong hover:underline">
              Field issues
              <ExternalLink className="size-3.5" aria-hidden />
            </Link>
            <Button variant="primary" size="sm" onClick={onCreate}>
              <Plus className="size-3.5" aria-hidden />
              New Field Case
            </Button>
          </>
        }
      />
      <Panel bodyClassName="p-0">
        <div className="flex flex-wrap items-center gap-2 px-3 pt-3">
          <SearchInput value={search} onChange={(q) => set({ q })} placeholder="Search site, customer, serial, model, FW…" className="w-full sm:w-72" />
          <MultiSelect label="Status" options={optionsFrom(FIELD_STATUS)} value={statuses} onChange={(v) => set({ status: v })} />
          <MultiSelect label="Severity" options={optionsFrom(SEVERITY)} value={severities} onChange={(v) => set({ severity: v })} />
          <label className="flex items-center gap-1.5 text-xs text-fg-muted">
            <input type="checkbox" checked={includeResolved} onChange={(e) => set({ resolved: e.target.checked ? '1' : '' })} className="accent-[var(--accent)]" />
            Include resolved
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
                <th className="w-20 py-2 pl-3 font-medium">Key</th>
                <th className="py-2 font-medium">Case</th>
                <th className="w-52 py-2 font-medium">Site</th>
                <th className="w-44 py-2 font-medium">Charger</th>
                <th className="w-24 py-2 font-medium">Severity</th>
                <th className="w-32 py-2 font-medium">Status</th>
                <th className="w-20 py-2 font-medium">Actions</th>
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
              {data?.items.map((c) => {
                const open = c.pendingActions.filter((a) => !a.done).length
                return (
                  <tr key={c.id} onClick={() => navigate(`/field/${c.id}`)} className="cursor-pointer border-b border-border hover:bg-surface-2">
                    <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                      <Link to={`/field/${c.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                        {c.key}
                      </Link>
                    </td>
                    <td className="py-2 pr-2">
                      <span className="font-medium text-fg">{c.title}</span>
                      {c.suspectedCause && <span className="block truncate text-2xs text-fg-subtle">Suspected: {c.suspectedCause}</span>}
                    </td>
                    <td className="py-2 text-2xs text-fg-muted">
                      <span className="flex items-center gap-1 text-fg">
                        <MapPin className="size-3 shrink-0" aria-hidden />
                        {c.site}
                      </span>
                      {c.location} · {c.customer}
                    </td>
                    <td className="py-2 text-2xs text-fg-muted">
                      {c.chargerModel}
                      <span className="block font-mono text-fg">FW {c.firmwareVersion}</span>
                    </td>
                    <td className="py-2">
                      <SpecBadge spec={SEVERITY[c.severity]} />
                    </td>
                    <td className="py-2">
                      <SpecBadge spec={FIELD_STATUS[c.status]} />
                    </td>
                    <td className={cn('py-2 text-2xs', open ? 'font-semibold text-fg' : 'text-fg-subtle')}>{open ? `${open} open` : '—'}</td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle">{relativeTime(c.updatedAt)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {data?.items.length === 0 && (
            <div className="py-6">
              <EmptyState message="No field cases match these filters." icon={FilterX} />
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
