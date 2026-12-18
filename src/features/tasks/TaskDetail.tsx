import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { Ban, ChevronRight, CircleDot, CornerDownRight, Hourglass, Pencil } from 'lucide-react'
import type { Task } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { EmptyState } from '@/components/ui/EmptyState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { PRIORITY, TASK_CATEGORY, TASK_STATUS, workKind } from '@/components/ui/badges'
import { dueLabel, formatDate, formatDateTime, hours, relativeTime, weekdayShort } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useTask, useTaskOp } from './hooks'
import { TaskActions } from './TaskActions'
import { TaskFormDialog } from './TaskFormDialog'
import { dueTone } from './due'

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-2xs text-fg-subtle">{label}</dt>
      <dd className="truncate text-xs font-medium text-fg">{children}</dd>
    </div>
  )
}

const QUICK_HOURS = [0.5, 1, 2]

function TimeLog({ task }: { task: Task }) {
  const op = useTaskOp()
  const [custom, setCustom] = useState('')
  const total = task.timeLog.reduce((sum, e) => sum + e.hours, 0)
  const entries = [...task.timeLog].sort((a, b) => b.date.localeCompare(a.date))
  const max = Math.max(1, ...entries.map((e) => e.hours))

  const log = (h: number) => op.mutate({ kind: 'logTime', id: task.id, hours: h })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const h = Number(custom)
    if (h > 0) log(h)
    setCustom('')
  }

  return (
    <Panel title="Time Log" info="Hours per day. Counts toward the planned vs unplanned split." actions={<span className="text-2xs text-fg-subtle">{hours(total)} total</span>}>
      <form onSubmit={submit} className="mb-3 flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-2xs text-fg-muted">Log today:</span>
        {QUICK_HOURS.map((h) => (
          <Button key={h} size="sm" disabled={op.isPending} onClick={() => log(h)}>
            +{hours(h)}
          </Button>
        ))}
        <input
          type="number"
          min="0.25"
          max="24"
          step="0.25"
          value={custom}
          onChange={(e) => setCustom(e.target.value)}
          placeholder="h"
          aria-label="Custom hours"
          className="h-7 w-16 rounded-sm border border-border-strong bg-surface px-2 text-xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring"
        />
        <Button size="sm" type="submit" disabled={!(Number(custom) > 0) || op.isPending}>
          Add
        </Button>
        {op.isError && <span className="text-2xs text-danger-ink">{op.error.message}</span>}
      </form>
      {entries.length === 0 ? (
        <p className="text-xs text-fg-subtle">No time logged yet.</p>
      ) : (
        <ul className="space-y-1">
          {entries.map((e) => (
            <li key={e.date} className="flex items-center gap-2 text-2xs">
              <span className="w-20 shrink-0 text-fg-muted">
                {weekdayShort(e.date)} {formatDate(e.date)}
              </span>
              <span className="h-2 flex-1 overflow-hidden rounded-full bg-surface-3">
                <span className="block h-full rounded-full" style={{ width: `${(e.hours / max) * 100}%`, background: task.planned ? 'var(--chart-1)' : 'var(--chart-2)' }} />
              </span>
              <span className="w-10 shrink-0 text-right font-medium tabular-nums text-fg">{hours(e.hours)}</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}

function TaskBody({ task }: { task: Task }) {
  const [editing, setEditing] = useState(false)
  const isActive = task.status === 'in_progress' && !task.pausedAt
  const due = task.dueDate && task.status !== 'done' ? dueLabel(task.dueDate) : null

  return (
    <>
      <nav className="mb-2 flex items-center gap-1 text-2xs text-fg-subtle" aria-label="Breadcrumb">
        <Link to="/tasks" className="hover:text-accent-strong hover:underline">
          My Tasks
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <span className="font-medium text-fg-muted">{task.key}</span>
      </nav>

      <header className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
            <span className="mr-2 font-mono text-accent-strong">{task.key}</span>
            {task.title}
          </h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {isActive ? (
              <span className="inline-flex h-[18px] items-center gap-1 rounded-full bg-accent px-2 text-2xs font-semibold text-accent-fg">
                <CircleDot className="size-3" aria-hidden />
                Active
              </span>
            ) : (
              <SpecBadge spec={task.status === 'in_progress' ? { label: 'Paused', tone: 'info' } : TASK_STATUS[task.status]} />
            )}
            <SpecBadge spec={PRIORITY[task.priority]} />
            <SpecBadge spec={TASK_CATEGORY[task.category]} />
            <SpecBadge spec={workKind(task.planned)} />
            {due && <span className={cn('text-2xs', dueTone[due.state])}>{due.text}</span>}
          </div>
        </div>
        <div className="flex items-start gap-2">
          <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
            <Pencil className="size-3.5" aria-hidden />
            Edit
          </Button>
          <TaskActions task={task} />
        </div>
      </header>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          {task.resumeNote && task.status !== 'done' && (
            <section className="rounded-md border border-accent bg-accent-soft/40 p-3">
              <p className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-accent-strong">
                <CornerDownRight className="size-3.5" aria-hidden />
                Where you stopped
              </p>
              <p className="mt-1 text-sm text-fg">{task.resumeNote}</p>
              {task.pausedAt && (
                <p className="mt-1 text-2xs text-fg-subtle" title={formatDateTime(task.pausedAt)}>
                  Paused {relativeTime(task.pausedAt)}
                </p>
              )}
            </section>
          )}

          {task.status === 'blocked' && (
            <section className="rounded-md border border-danger/40 bg-danger-soft/50 p-3">
              <p className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-danger-ink">
                <Ban className="size-3.5" aria-hidden />
                Blocked
              </p>
              <p className="mt-1 text-sm text-fg">{task.blockedReason ?? 'No reason recorded.'}</p>
            </section>
          )}

          {task.waitingOn && task.status !== 'done' && (
            <section className="flex items-center gap-2 rounded-md border border-border bg-surface px-3 py-2 text-xs">
              <Hourglass className="size-4 text-fg-muted" aria-hidden />
              Waiting on <span className="font-semibold text-fg">{task.waitingOn}</span>
              <span className="text-2xs text-fg-subtle">· since {relativeTime(task.updatedAt)}</span>
            </section>
          )}

          <Panel title="Description">
            {task.description ? <p className="text-xs leading-relaxed text-fg">{task.description}</p> : <p className="text-xs text-fg-subtle">No description.</p>}
          </Panel>

          <TimeLog task={task} />
        </div>

        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3">
              <Fact label="Due">{task.dueDate ? formatDate(task.dueDate) : '—'}</Fact>
              <Fact label="Work type">{workKind(task.planned).label}</Fact>
              <Fact label="Created">
                <span title={formatDateTime(task.createdAt)}>{formatDate(task.createdAt)}</span>
              </Fact>
              <Fact label="Updated">
                <span title={formatDateTime(task.updatedAt)}>{relativeTime(task.updatedAt)}</span>
              </Fact>
              {task.completedAt && <Fact label="Completed">{formatDate(task.completedAt)}</Fact>}
            </dl>
          </Panel>
          <LinkedRecords refs={task.links} owner={{ type: 'task', id: task.id }} />
          <ActivityTimeline entity={{ type: 'task', id: task.id }} />
        </aside>
      </div>

      {editing && <TaskFormDialog task={task} onClose={() => setEditing(false)} />}
    </>
  )
}

export function TaskDetail({ id }: { id: string }) {
  const { data: task, isPending, isError } = useTask(id)
  if (isPending) return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label="Loading task" />
  if (isError)
    return (
      <Panel>
        <EmptyState message={`Task "${id}" was not found.`} />
        <p className="text-center">
          <Link to="/tasks" className="text-xs font-medium text-accent-strong hover:underline">
            Back to My Tasks
          </Link>
        </p>
      </Panel>
    )
  return <TaskBody task={task} />
}
