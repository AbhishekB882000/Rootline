import { useRef, useState, type FormEvent } from 'react'
import { CornerDownLeft, Plus } from 'lucide-react'
import type { Priority, Task, TaskCategory } from '@/types'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { PRIORITY, TASK_CATEGORY, optionsFrom } from '@/components/ui/badges'
import { cn } from '@/lib/cn'
import { useActiveTask, useCreateTask, useTaskOp } from './hooks'
import { PauseDialog } from './TaskDialogs'
import { DUE_PRESETS, resolveDue, type DuePreset } from './due'

/**
 * One-line capture. Unplanned work is flagged at entry so its cost shows up in the
 * planned-vs-unplanned view; "Start now" handles an interruption in one step.
 */
export function QuickAdd() {
  const inputRef = useRef<HTMLInputElement>(null)
  const create = useCreateTask()
  const op = useTaskOp()
  const { data: active } = useActiveTask()

  const [title, setTitle] = useState('')
  const [planned, setPlanned] = useState(true)
  const [category, setCategory] = useState<TaskCategory>('validation')
  const [priority, setPriority] = useState<Priority>('medium')
  const [due, setDue] = useState<DuePreset>('today')
  const [startNow, setStartNow] = useState(false)
  const [switchTo, setSwitchTo] = useState<Task | null>(null)

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    create.mutate(
      { title: title.trim(), planned, category, priority, dueDate: resolveDue(due) },
      {
        onSuccess: (task) => {
          setTitle('')
          setStartNow(false)
          inputRef.current?.focus()
          if (!startNow) return
          if (active) setSwitchTo(task)
          else op.mutate({ kind: 'start', id: task.id })
        },
      },
    )
  }

  return (
    <>
    <form onSubmit={submit} className="rounded-md border border-border bg-surface p-2.5 shadow-card" aria-label="Quick add task">
      <div className="flex items-center gap-2">
        <Plus className="size-4 shrink-0 text-accent-strong" aria-hidden />
        <input
          ref={inputRef}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Add a task… e.g. Check CP voltage drop on HD120-07 (Enter to add)"
          aria-label="Task title"
          className="h-8 min-w-0 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle"
        />
        <button
          type="submit"
          disabled={!title.trim() || create.isPending}
          className="flex h-7 shrink-0 items-center gap-1.5 rounded-sm bg-accent px-2.5 text-xs font-medium text-accent-fg hover:bg-accent-hover disabled:opacity-50"
        >
          Add
          <CornerDownLeft className="size-3" aria-hidden />
        </button>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-border pt-2">
        <div role="radiogroup" aria-label="Planned or unplanned" className="flex h-7 overflow-hidden rounded-sm border border-border-strong text-2xs font-medium">
          {[true, false].map((p) => (
            <button
              key={String(p)}
              type="button"
              role="radio"
              aria-checked={planned === p}
              onClick={() => setPlanned(p)}
              className={cn(
                'px-2.5',
                planned === p ? (p ? 'bg-accent-soft text-accent-strong' : 'bg-major-soft text-major-ink') : 'bg-surface text-fg-muted hover:bg-surface-2',
              )}
            >
              {p ? 'Planned' : 'Unplanned'}
            </button>
          ))}
        </div>
        <FilterSelect aria-label="Category" placeholder="Category" options={optionsFrom(TASK_CATEGORY)} value={category} onChange={(e) => setCategory((e.target.value || 'validation') as TaskCategory)} className="w-32" />
        <FilterSelect aria-label="Priority" placeholder="Priority" options={optionsFrom(PRIORITY)} value={priority} onChange={(e) => setPriority((e.target.value || 'medium') as Priority)} className="w-32" />
        <FilterSelect aria-label="Due" placeholder="Due" options={DUE_PRESETS} value={due} onChange={(e) => setDue((e.target.value || 'none') as DuePreset)} className="w-36" />
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          <input type="checkbox" checked={startNow} onChange={(e) => setStartNow(e.target.checked)} className="accent-[var(--accent)]" />
          Start now
        </label>
        {(create.isError || op.isError) && <span className="text-2xs text-danger-ink">{(create.error ?? op.error)?.message}</span>}
      </div>
    </form>
    {/* Outside the form: the dialog has its own form. */}
    {switchTo && active && <PauseDialog task={active} switchTo={switchTo} onDone={() => setSwitchTo(null)} />}
    </>
  )
}
