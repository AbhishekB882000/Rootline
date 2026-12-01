import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { IssueSource, IssueStatus, Severity } from '@/types'
import type { IssueQuery } from '@/services'

export const PAGE_SIZE = 25

export type SourceLens = IssueSource | 'all'

export interface IssueFilters {
  search: string
  source: SourceLens
  statuses: IssueStatus[]
  severities: Severity[]
  owner: string
  includeClosed: boolean
  page: number
}

const csv = <T extends string>(v: string | null): T[] => (v ? (v.split(',') as T[]) : [])

/** Filter state lives in the URL so views are shareable, bookmarkable and survive refresh. */
export function useIssueFilters() {
  const [params, setParams] = useSearchParams()

  const filters: IssueFilters = useMemo(
    () => ({
      search: params.get('q') ?? '',
      source: (params.get('source') as SourceLens | null) ?? 'all',
      statuses: csv<IssueStatus>(params.get('status')),
      severities: csv<Severity>(params.get('severity')),
      owner: params.get('owner') ?? '',
      includeClosed: params.get('closed') === '1' || csv<IssueStatus>(params.get('status')).includes('closed'),
      page: Math.max(1, Number(params.get('page')) || 1),
    }),
    [params],
  )

  const update = useCallback(
    (patch: Partial<IssueFilters>) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          const set = (key: string, value: string) => (value ? next.set(key, value) : next.delete(key))
          if (patch.search !== undefined) set('q', patch.search)
          if (patch.source !== undefined) set('source', patch.source === 'all' ? '' : patch.source)
          if (patch.statuses !== undefined) set('status', patch.statuses.join(','))
          if (patch.severities !== undefined) set('severity', patch.severities.join(','))
          if (patch.owner !== undefined) set('owner', patch.owner)
          if (patch.includeClosed !== undefined) set('closed', patch.includeClosed ? '1' : '')
          // Any filter change returns to page 1.
          set('page', patch.page && patch.page > 1 ? String(patch.page) : '')
          return next
        },
        { replace: true },
      )
    },
    [setParams],
  )

  /** Replace all filters with a saved query string. */
  const apply = useCallback((queryString: string) => setParams(new URLSearchParams(queryString), { replace: true }), [setParams])

  const query: IssueQuery = useMemo(
    () => ({
      search: filters.search || undefined,
      source: filters.source === 'all' ? undefined : filters.source,
      status: filters.statuses.length ? filters.statuses : undefined,
      severity: filters.severities.length ? filters.severities : undefined,
      owner: filters.owner || undefined,
      openOnly: !filters.includeClosed,
      offset: (filters.page - 1) * PAGE_SIZE,
      limit: PAGE_SIZE,
    }),
    [filters],
  )

  /** Current filters as a query string (without page), for saving. */
  const current = useMemo(() => {
    const p = new URLSearchParams(params)
    p.delete('page')
    p.delete('new')
    return p.toString()
  }, [params])

  return { filters, query, update, apply, current }
}
