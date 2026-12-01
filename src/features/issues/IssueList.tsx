import { Link, useNavigate } from 'react-router'
import { FilterX, Plus } from 'lucide-react'
import type { IssueSource } from '@/types'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { SearchInput } from '@/components/ui/SearchInput'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { Segmented } from '@/components/ui/Segmented'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { ISSUE_SOURCE, ISSUE_STATUS, PRIORITY, SEVERITY, optionsFrom } from '@/components/ui/badges'
import { relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useIssueSourceCounts, useIssues, useOwners } from './hooks'
import { PAGE_SIZE, useIssueFilters, type SourceLens } from './useIssueFilters'
import { SavedFilters } from './SavedFilters'

const SOURCES: IssueSource[] = ['validation', 'production', 'field', 'other']

const severityDot = { critical: 'bg-danger', major: 'bg-major', minor: 'bg-warning' } as const

interface IssueListProps {
  onCreate: () => void
}

/** Issues across all sources. Production and Field are lenses (source filter) on the same list. */
export function IssueList({ onCreate }: IssueListProps) {
  const navigate = useNavigate()
  const { filters, query, update, apply, current } = useIssueFilters()
  const { data, isPending, isFetching } = useIssues(query)
  const { data: counts } = useIssueSourceCounts(query)
  const { data: owners = [] } = useOwners()

  const lensOptions = [
    { value: 'all' as SourceLens, label: 'All sources', count: counts?.all },
    ...SOURCES.map((s) => ({ value: s as SourceLens, label: ISSUE_SOURCE[s].label, count: counts?.[s] })),
  ]
  const hasFilters = Boolean(current)

  return (
    <>
      <PageHeader
        title="Issues"
        meta="One list for bugs from validation, production and the field — discovery to closure"
        actions={
          <Button variant="primary" size="sm" onClick={onCreate}>
            <Plus className="size-3.5" aria-hidden />
            New Issue
          </Button>
        }
      />

      <Panel bodyClassName="p-0">
        <div className="space-y-2.5 px-3 pt-3">
          <Segmented ariaLabel="Issue source" value={filters.source} onChange={(source) => update({ source })} options={lensOptions} />
          <div className="flex flex-wrap items-center gap-2">
            <SearchInput value={filters.search} onChange={(search) => update({ search })} placeholder="Search key, title, model, FW, tag…" className="w-full sm:w-72" />
            <MultiSelect label="Status" options={optionsFrom(ISSUE_STATUS)} value={filters.statuses} onChange={(statuses) => update({ statuses })} />
            <MultiSelect label="Severity" options={optionsFrom(SEVERITY)} value={filters.severities} onChange={(severities) => update({ severities })} />
            <FilterSelect
              aria-label="Owner"
              placeholder="Any owner"
              options={owners.map((o) => ({ value: o, label: o }))}
              value={filters.owner}
              onChange={(e) => update({ owner: e.target.value })}
              className="w-40"
            />
            <label className="flex items-center gap-1.5 text-xs text-fg-muted">
              <input type="checkbox" checked={filters.includeClosed} onChange={(e) => update({ includeClosed: e.target.checked })} className="accent-[var(--accent)]" />
              Include closed
            </label>
            {hasFilters && (
              <button type="button" onClick={() => apply('')} className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline">
                <FilterX className="size-3.5" aria-hidden />
                Clear
              </button>
            )}
          </div>
          <SavedFilters current={current} onApply={apply} />
        </div>

        <div className={cn('mt-2 overflow-x-auto transition-opacity', isFetching && !isPending && 'opacity-70')}>
          <table className="w-full min-w-[920px] text-left text-xs">
            <thead>
              <tr className="border-y border-border bg-surface-2 text-2xs text-fg-muted">
                <th className="w-24 py-2 pl-3 font-medium">Key</th>
                <th className="py-2 font-medium">Title</th>
                <th className="w-24 py-2 font-medium">Source</th>
                <th className="w-24 py-2 font-medium">Severity</th>
                <th className="w-28 py-2 font-medium">Status</th>
                <th className="w-24 py-2 font-medium">Priority</th>
                <th className="w-44 py-2 font-medium">Model · FW</th>
                <th className="w-36 py-2 font-medium">Owner</th>
                <th className="w-20 py-2 pr-3 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody>
              {isPending &&
                Array.from({ length: 6 }, (_, i) => (
                  <tr key={i} className="border-b border-border">
                    <td colSpan={9} className="px-3 py-2.5">
                      <div className="h-4 animate-pulse rounded bg-surface-2" />
                    </td>
                  </tr>
                ))}
              {data?.items.map((issue) => (
                <tr
                  key={issue.id}
                  onClick={() => navigate(`/issues/${issue.id}`)}
                  className="cursor-pointer border-b border-border hover:bg-surface-2"
                >
                  <td className="py-2 pl-3">
                    <span className="flex items-center gap-2">
                      <span className={cn('size-1.5 shrink-0 rounded-full', severityDot[issue.severity])} aria-hidden />
                      <Link to={`/issues/${issue.id}`} onClick={(e) => e.stopPropagation()} className="font-mono text-2xs font-semibold text-accent-strong hover:underline">
                        {issue.key}
                      </Link>
                    </span>
                  </td>
                  <td className="max-w-0 py-2 pr-3">
                    <span className="block truncate font-medium text-fg">{issue.title}</span>
                    {issue.tags.length > 0 && <span className="block truncate text-2xs text-fg-subtle">{issue.tags.map((t) => `#${t}`).join(' ')}</span>}
                  </td>
                  <td className="py-2">
                    <SpecBadge spec={ISSUE_SOURCE[issue.source]} />
                  </td>
                  <td className="py-2">
                    <SpecBadge spec={SEVERITY[issue.severity]} />
                  </td>
                  <td className="py-2">
                    <SpecBadge spec={ISSUE_STATUS[issue.status]} />
                  </td>
                  <td className="py-2 text-2xs text-fg-muted">{PRIORITY[issue.priority].label}</td>
                  <td className="py-2 text-2xs text-fg-muted">
                    {issue.chargerModel}
                    <span className="block font-mono text-fg">FW {issue.firmwareVersion}</span>
                  </td>
                  <td className="truncate py-2 text-2xs text-fg-muted">{issue.owner}</td>
                  <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle">{relativeTime(issue.updatedAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data && data.items.length === 0 && (
            <div className="py-6">
              <EmptyState message="No issues match these filters." icon={FilterX} />
            </div>
          )}
        </div>

        {data && data.total > 0 && (
          <div className="px-3 pb-2">
            <Pagination page={filters.page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(page) => update({ page })} />
          </div>
        )}
      </Panel>
    </>
  )
}
