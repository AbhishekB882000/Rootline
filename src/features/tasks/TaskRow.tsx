import { Link, useNavigate } from 'react-router'
import { Ban, CheckCircle2, Circle, CircleDot, CornerDownRight, Hourglass, PauseCircle } from 'lucide-react'
import type { Task } from '@/types'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { PRIORITY, TASK_CATEGORY, workKind } from '@/components/ui/badges'
import { dueLabel, formatDate, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { TaskActions } from './TaskActions'
import { dueTone } from './due'

function StateIcon({ task }: { task: Task }) {
  if (task.status === 'done') return <CheckCircle2 className="size-4 text-success-ink" aria-label="Done" />
  if (task.status === 'blocked') return <Ban className="size-4 text-danger-ink" aria-label="Blocked" />
  if (task.status === 'in_progress')
    return task.pausedAt ? <PauseCircle className="size-4 text-info-ink" aria-label="Paused" /> : <CircleDot className="size-4 animate-pulse text-accent-strong" aria-label="Active" />
  return <Circle className="size-4 text-fg-subtle" aria-label="To do" />
}

/** One task in a list: state, title, badges, due, and the context line (resume note / blocker / wait). */
export function TaskRow({ task }: { task: Task }) {
  const navigate = useNavigate()
  const due = task.dueDate && task.status !== 'done' ? dueLabel(task.dueDate) : null
  const done = task.status === 'done'

  return (
    <li
      onClick={() => navigate(`/tasks/${task.id}`)}
      className="group flex cursor-pointer items-start gap-3 border-b border-border px-3 py-2.5 last:border-b-0 hover:bg-surface-2"
    >
      <span className="mt-0.5 shrink-0">
        <StateIcon task={task} />
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Link to={`/tasks/${task.id}`} onClick={(e) => e.stopPropagation()} className="font-mono text-2xs font-semibold text-accent-strong hover:underline">
            {task.key}
          </Link>
          <span className={cn('min-w-0 text-xs font-medium', done ? 'text-fg-subtle line-through' : 'text-fg')}>{task.title}</span>
        </div>

        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          <SpecBadge spec={TASK_CATEGORY[task.category]} />
          <SpecBadge spec={PRIORITY[task.priority]} />
          {!task.planned && <SpecBadge spec={workKind(false)} />}
          {due && <span className={cn('text-2xs', dueTone[due.state])}>{due.text}</span>}
          {done && task.completedAt && <span className="text-2xs text-fg-subtle">Done {formatDate(task.completedAt)}</span>}
        </div>

        {task.status === 'blocked' && task.blockedReason && (
          <p className="mt-1.5 flex items-start gap-1.5 text-2xs text-danger-ink">
            <Ban className="mt-px size-3 shrink-0" aria-hidden />
            <span>{task.blockedReason}</span>
          </p>
        )}
        {task.waitingOn && !done && (
          <p className="mt-1 flex items-center gap-1.5 text-2xs text-fg-muted">
            <Hourglass className="size-3 shrink-0" aria-hidden />
            Waiting on <span className="font-medium text-fg">{task.waitingOn}</span>
          </p>
        )}
        {task.resumeNote && (task.status === 'in_progress' || task.status === 'blocked') && (
          <p className="mt-1.5 flex items-start gap-1.5 rounded-sm border-l-2 border-accent bg-accent-soft/40 px-2 py-1 text-2xs text-fg">
            <CornerDownRight className="mt-px size-3 shrink-0 text-accent-strong" aria-hidden />
            <span>
              {task.resumeNote}
              {task.pausedAt && <span className="ml-1.5 text-fg-subtle">· paused {relativeTime(task.pausedAt)}</span>}
            </span>
          </p>
        )}
      </div>

      <div className="shrink-0">
        <TaskActions task={task} compact />
      </div>
    </li>
  )
}
