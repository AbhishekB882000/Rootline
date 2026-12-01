import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { TaskCategory } from '@/types'
import { TASK_VIEWS, type TaskQuery, type TaskView } from '@/services'

export const PAGE_SIZE = 25

export type PlanLens = 'all' | 'planned' | 'unplanned'

export interface TaskFilters {
  view: TaskView
  plan: PlanLens
  categories: TaskCategory[]
  search: string
  page: number
}

const asView = (v: string | null): TaskView => (TASK_VIEWS.includes(v as TaskView) ? (v as TaskView) : 'today')
const asPlan = (v: string | null): PlanLens => (v === 'planned' || v === 'unplanned' ? v : 'all')

/** Task filters live in the URL, like Issues, so views are bookmarkable and survive refresh. */
export function useTaskFilters() {
  const [params, setParams] = useSearchParams()

  const filters: TaskFilters = useMemo(
    () => ({
      view: asView(params.get('view')),
      plan: asPlan(params.get('plan')),
      categories: (params.get('category')?.split(',').filter(Boolean) ?? []) as TaskCategory[],
      search: params.get('q') ?? '',
      page: Math.max(1, Number(params.get('page')) || 1),
    }),
    [params],
  )

  const update = useCallback(
    (patch: Partial<TaskFilters>) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          const set = (key: string, value: string) => (value ? next.set(key, value) : next.delete(key))
          if (patch.view !== undefined) set('view', patch.view === 'today' ? '' : patch.view)
          if (patch.plan !== undefined) set('plan', patch.plan === 'all' ? '' : patch.plan)
          if (patch.categories !== undefined) set('category', patch.categories.join(','))
          if (patch.search !== undefined) set('q', patch.search)
          set('page', patch.page && patch.page > 1 ? String(patch.page) : '')
          return next
        },
        { replace: true },
      )
    },
    [setParams],
  )

  // Today is a short, grouped list, so it is not paginated.
  const paged = filters.view !== 'today'
  const query: TaskQuery = useMemo(
    () => ({
      view: filters.view,
      planned: filters.plan === 'all' ? undefined : filters.plan === 'planned',
      category: filters.categories.length ? filters.categories : undefined,
      search: filters.search || undefined,
      offset: paged ? (filters.page - 1) * PAGE_SIZE : undefined,
      limit: paged ? PAGE_SIZE : undefined,
    }),
    [filters, paged],
  )

  const hasFilters = filters.plan !== 'all' || filters.categories.length > 0 || Boolean(filters.search)

  return { filters, query, update, hasFilters }
}
