import { Link } from 'react-router'
import { CircleDot, Coffee, FilterX, Plus } from 'lucide-react'
import type { Task } from '@/types'
import type { TaskView } from '@/services'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { SearchInput } from '@/components/ui/SearchInput'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { Segmented } from '@/components/ui/Segmented'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { TASK_CATEGORY, optionsFrom } from '@/components/ui/badges'
import { dueLabel, hours, percent, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useActiveTask, useTaskViewCounts, useTaskWeek, useTasks } from './hooks'
import { PAGE_SIZE, useTaskFilters, type PlanLens } from './useTaskFilters'
import { QuickAdd } from './QuickAdd'
import { TaskActions } from './TaskActions'
import { TaskRow } from './TaskRow'

const VIEW_LABEL: Record<TaskView, string> = {
  today: 'Today',
  upcoming: 'Upcoming',
  waiting: 'Waiting on others',
  blocked: 'Blocked',
  open: 'All open',
  done: 'Done',
}

const VIEW_EMPTY: Record<TaskView, string> = {
  today: 'Nothing due today and nothing in progress.',
  upcoming: 'No upcoming tasks with a due date.',
  waiting: 'Not waiting on anyone.',
  blocked: 'Nothing is blocked.',
  open: 'No open tasks.',
  done: 'No completed tasks.',
}

const PLAN_OPTIONS: { value: Exclude<PlanLens, 'all'>; label: string }[] = [
  { value: 'planned', label: 'Planned only' },
  { value: 'unplanned', label: 'Unplanned only' },
]

/** Today is grouped by what to do first: the active task, overdue, paused mid-way, then due today. */
function groupToday(tasks: Task[]): { title: string; tasks: Task[] }[] {
  const active: Task[] = []
  const overdue: Task[] = []
  const paused: Task[] = []
  const dueToday: Task[] = []
  for (const t of tasks) {
    if (t.status === 'in_progress' && !t.pausedAt) active.push(t)
    else if (t.dueDate && dueLabel(t.dueDate).state === 'overdue') overdue.push(t)
    else if (t.status === 'in_progress') paused.push(t)
    else dueToday.push(t)
  }
  return [
    { title: 'Working on now', tasks: active },
    { title: 'Overdue', tasks: overdue },
    { title: 'Resume where you left off', tasks: paused },
    { title: 'Due today', tasks: dueToday },
  ].filter((g) => g.tasks.length > 0)
}

function WeekSummary() {
  const { data } = useTaskWeek()
  if (!data) return null
  const total = data.plannedHours + data.unplannedHours
  return (
    <span>
      This week: {hours(data.plannedHours)} planned · <span className="font-medium text-major-ink">{hours(data.unplannedHours)} unplanned</span>
      {total > 0 && ` (${percent(data.unplannedHours / total)})`} · {data.interruptions} interruption{data.interruptions === 1 ? '' : 's'} logged
    </span>
  )
}

/** What you're on right now, or a nudge to pick something up. */
function ActiveBanner() {
  const { data: active, isPending } = useActiveTask()
  if (isPending) return null
  if (!active)
    return (
      <div className="mb-3 flex items-center gap-2 rounded-md border border-dashed border-border-strong bg-surface px-3 py-2 text-xs text-fg-muted">
        <Coffee className="size-4 shrink-0" aria-hidden />
        Nothing active. Start a task below or resume one you paused; pausing always asks where you stopped.
      </div>
    )
  return (
    <div className="mb-3 flex flex-wrap items-center gap-3 rounded-md border border-accent bg-accent-soft/50 px-3 py-2">
      <CircleDot className="size-4 shrink-0 animate-pulse text-accent-strong" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-2xs font-semibold uppercase tracking-wider text-accent-strong">Working on now</p>
        <p className="truncate text-sm font-medium text-fg">
          <Link to={`/tasks/${active.id}`} className="mr-1.5 font-mono text-xs text-accent-strong hover:underline">
            {active.key}
          </Link>
          {active.title}
        </p>
        <p className="text-2xs text-fg-subtle">Last update {relativeTime(active.updatedAt)}</p>
      </div>
      <TaskActions task={active} />
    </div>
  )
}

export function TaskList({ onCreate }: { onCreate: () => void }) {
  const { filters, query, update, hasFilters } = useTaskFilters()
  const { data, isPending, isFetching } = useTasks(query)
  const { data: counts } = useTaskViewCounts(query)

  const viewOptions = (Object.keys(VIEW_LABEL) as TaskView[]).map((v) => ({ value: v, label: VIEW_LABEL[v], count: counts?.[v] }))
  const groups = filters.view === 'today' && data ? groupToday(data.items) : null

  return (
    <>
      <PageHeader
        title="My Tasks"
        meta={<WeekSummary />}
        actions={
          <Button variant="primary" size="sm" onClick={onCreate}>
            <Plus className="size-3.5" aria-hidden />
            New Task
          </Button>
        }
      />

      <ActiveBanner />
      <QuickAdd />

      <Panel className="mt-3" bodyClassName="p-0">
        <div className="space-y-2.5 px-3 pt-3">
          <Segmented ariaLabel="Task view" value={filters.view} onChange={(view) => update({ view })} options={viewOptions} />
          <div className="flex flex-wrap items-center gap-2">
            <SearchInput value={filters.search} onChange={(search) => update({ search })} placeholder="Search key, title, resume note, waiting on…" className="w-full sm:w-72" />
            <FilterSelect
              aria-label="Planned or unplanned"
              placeholder="Planned + unplanned"
              options={PLAN_OPTIONS}
              value={filters.plan === 'all' ? '' : filters.plan}
              onChange={(e) => update({ plan: (e.target.value || 'all') as PlanLens })}
              className="w-44"
            />
            <MultiSelect label="Category" options={optionsFrom(TASK_CATEGORY)} value={filters.categories} onChange={(categories) => update({ categories })} />
            {hasFilters && (
              <button
                type="button"
                onClick={() => update({ plan: 'all', categories: [], search: '' })}
                className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline"
              >
                <FilterX className="size-3.5" aria-hidden />
                Clear
              </button>
            )}
          </div>
        </div>

        <div className={cn('mt-2 border-t border-border transition-opacity', isFetching && !isPending && 'opacity-70')}>
          {isPending && (
            <div className="space-y-2 p-3">
              {Array.from({ length: 5 }, (_, i) => (
                <div key={i} className="h-12 animate-pulse rounded bg-surface-2" />
              ))}
            </div>
          )}

          {data && data.items.length === 0 && (
            <div className="py-6">
              <EmptyState message={hasFilters ? 'No tasks match these filters.' : VIEW_EMPTY[filters.view]} icon={FilterX} />
            </div>
          )}

          {groups?.map((g) => (
            <section key={g.title}>
              <h3 className="flex items-center gap-2 border-b border-border bg-surface-2 px-3 py-1.5 text-2xs font-semibold uppercase tracking-wider text-fg-muted">
                {g.title}
                <span className="rounded-full bg-surface-3 px-1.5 tabular-nums">{g.tasks.length}</span>
              </h3>
              <ul>
                {g.tasks.map((t) => (
                  <TaskRow key={t.id} task={t} />
                ))}
              </ul>
            </section>
          ))}

          {!groups && data && data.items.length > 0 && (
            <ul>
              {data.items.map((t) => (
                <TaskRow key={t.id} task={t} />
              ))}
            </ul>
          )}
        </div>

        {!groups && data && data.total > 0 && (
          <div className="border-t border-border px-3 pb-2">
            <Pagination page={filters.page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(page) => update({ page })} />
          </div>
        )}
      </Panel>
    </>
  )
}
