import { useState, type MouseEvent, type ReactNode } from 'react'
import { Ban, Check, Pause, Play, RotateCcw, Unlock, type LucideIcon } from 'lucide-react'
import type { Task } from '@/types'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { useActiveTask, useTaskOp } from './hooks'
import { BlockDialog, PauseDialog } from './TaskDialogs'

interface ActionDef {
  key: string
  label: string
  icon: LucideIcon
  primary?: boolean
  run: () => void
}

interface TaskActionsProps {
  task: Task
  /** Icon-only buttons for list rows. */
  compact?: boolean
}

/** State actions for a task. Pause and block open dialogs; starting while another task is active asks to pause it first. */
export function TaskActions({ task, compact }: TaskActionsProps) {
  const op = useTaskOp()
  const { data: active } = useActiveTask()
  const [dialog, setDialog] = useState<'pause' | 'switch' | 'block' | null>(null)
  const isActive = task.status === 'in_progress' && !task.pausedAt
  const close = () => setDialog(null)

  const start = () => (active && active.id !== task.id ? setDialog('switch') : op.mutate({ kind: 'start', id: task.id }))

  const actions: ActionDef[] = []
  if (task.status === 'todo') actions.push({ key: 'start', label: 'Start', icon: Play, primary: true, run: start })
  if (task.status === 'in_progress')
    actions.push(
      isActive
        ? { key: 'pause', label: 'Pause', icon: Pause, primary: true, run: () => setDialog('pause') }
        : { key: 'resume', label: 'Resume', icon: Play, primary: true, run: start },
    )
  if (task.status === 'blocked') actions.push({ key: 'unblock', label: 'Unblock', icon: Unlock, primary: true, run: () => op.mutate({ kind: 'unblock', id: task.id }) })
  if (task.status === 'todo' || task.status === 'in_progress') actions.push({ key: 'block', label: 'Block', icon: Ban, run: () => setDialog('block') })
  if (task.status !== 'done') actions.push({ key: 'done', label: 'Done', icon: Check, run: () => op.mutate({ kind: 'complete', id: task.id }) })
  else actions.push({ key: 'reopen', label: 'Reopen', icon: RotateCcw, run: () => op.mutate({ kind: 'reopen', id: task.id }) })

  // Rows are clickable; keep action clicks from opening the task.
  const stop = (e: MouseEvent) => e.stopPropagation()

  let buttons: ReactNode
  if (compact) {
    buttons = actions.map((a) => (
      <button
        key={a.key}
        type="button"
        title={`${a.label} ${task.key}`}
        aria-label={`${a.label} ${task.key}`}
        disabled={op.isPending}
        onClick={a.run}
        className={cn(
          'flex size-7 items-center justify-center rounded-sm border transition-colors disabled:opacity-50',
          a.primary ? 'border-accent text-accent-strong hover:bg-accent-soft' : 'border-transparent text-fg-subtle hover:border-border hover:bg-surface-2 hover:text-fg',
        )}
      >
        <a.icon className="size-3.5" aria-hidden />
      </button>
    ))
  } else {
    buttons = actions.map((a) => (
      <Button key={a.key} size="sm" variant={a.primary ? 'primary' : 'secondary'} disabled={op.isPending} onClick={a.run}>
        <a.icon className="size-3.5" aria-hidden />
        {a.label}
      </Button>
    ))
  }

  return (
    <div onClick={stop} className="flex flex-col items-end gap-1">
      <div className={cn('flex items-center', compact ? 'gap-0.5' : 'flex-wrap gap-2')}>{buttons}</div>
      {op.isError && <p className="max-w-64 text-right text-2xs text-danger-ink">{op.error.message}</p>}
      {dialog === 'pause' && <PauseDialog task={task} onDone={close} />}
      {dialog === 'switch' && active && <PauseDialog task={active} switchTo={task} onDone={close} />}
      {dialog === 'block' && <BlockDialog task={task} onDone={close} />}
    </div>
  )
}
