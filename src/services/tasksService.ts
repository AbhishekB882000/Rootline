import type { Priority, Task, TaskCategory, TaskStatus } from '@/types'
import { db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, respond, type Page, type PageQuery } from './db'

/**
 * Saved lenses on the task list.
 * - today: being worked on, paused mid-way, overdue or due today (blocked tasks live in their own view)
 * - upcoming: open, due after today
 * - waiting: open and waiting on a person/team
 */
export type TaskView = 'today' | 'upcoming' | 'waiting' | 'blocked' | 'open' | 'done'

export const TASK_VIEWS: TaskView[] = ['today', 'upcoming', 'waiting', 'blocked', 'open', 'done']

export interface TaskQuery extends PageQuery {
  view?: TaskView
  status?: TaskStatus | TaskStatus[]
  category?: TaskCategory | TaskCategory[]
  planned?: boolean
  /** Only tasks with someone to wait on (and not done). */
  waiting?: boolean
  search?: string
}

export interface TaskWeekSummary {
  plannedHours: number
  unplannedHours: number
  /** Unplanned tasks created since Monday. */
  interruptions: number
}

const asArray = <T>(v: T | T[] | undefined): T[] | undefined => (v === undefined ? undefined : Array.isArray(v) ? v : [v])

const priorityRank: Record<Priority, number> = { critical: 0, high: 1, medium: 2, low: 3 }

function endOfToday(): number {
  const d = new Date()
  d.setHours(23, 59, 59, 999)
  return d.getTime()
}

function startOfWeek(): number {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return d.getTime()
}

/** Being worked on right now: in progress and not paused. At most one at a time. */
export const isActive = (t: Task): boolean => t.status === 'in_progress' && !t.pausedAt

const isOpen = (t: Task): boolean => t.status !== 'done'
const dueBy = (t: Task, ms: number): boolean => Boolean(t.dueDate) && new Date(t.dueDate as string).getTime() <= ms

function inView(t: Task, view: TaskView): boolean {
  switch (view) {
    case 'today':
      return isOpen(t) && t.status !== 'blocked' && (t.status === 'in_progress' || dueBy(t, endOfToday()))
    case 'upcoming':
      return isOpen(t) && t.status !== 'in_progress' && Boolean(t.dueDate) && !dueBy(t, endOfToday())
    case 'waiting':
      return isOpen(t) && Boolean(t.waitingOn)
    case 'blocked':
      return t.status === 'blocked'
    case 'open':
      return isOpen(t)
    case 'done':
      return t.status === 'done'
  }
}

const byPriorityThenDue = (a: Task, b: Task) => priorityRank[a.priority] - priorityRank[b.priority] || (a.dueDate ?? '9').localeCompare(b.dueDate ?? '9')
const byDue = (a: Task, b: Task) => (a.dueDate ?? '9').localeCompare(b.dueDate ?? '9') || priorityRank[a.priority] - priorityRank[b.priority]
const byCompleted = (a: Task, b: Task) => (b.completedAt ?? '').localeCompare(a.completedAt ?? '')

function filterTasks(q: TaskQuery): Task[] {
  const statuses = asArray(q.status)
  const categories = asArray(q.category)
  const sort = q.view === 'done' ? byCompleted : q.view === 'upcoming' ? byDue : byPriorityThenDue
  return db.tasks
    .filter((t) => !q.view || inView(t, q.view))
    .filter((t) => !statuses || statuses.includes(t.status))
    .filter((t) => !categories || categories.includes(t.category))
    .filter((t) => q.planned === undefined || t.planned === q.planned)
    .filter((t) => !q.waiting || (Boolean(t.waitingOn) && t.status !== 'done'))
    .filter((t) => matchesText(q.search, t.key, t.title, t.description, t.resumeNote, t.waitingOn))
    .sort(sort)
}

export type NewTask = Pick<Task, 'title' | 'category' | 'priority' | 'planned'> &
  Partial<Pick<Task, 'description' | 'dueDate' | 'links' | 'waitingOn'>>

export type TaskPatch = Partial<Pick<Task, 'title' | 'description' | 'category' | 'priority' | 'planned' | 'dueDate' | 'waitingOn'>>

export interface BlockInput {
  reason: string
  waitingOn?: string
  /** Optional: where work stopped, if it had started. */
  resumeNote?: string
}

function touch(task: Task): string {
  task.updatedAt = nowIso()
  return task.updatedAt
}

export const tasksService = {
  list(query: TaskQuery = {}): Promise<Page<Task>> {
    return respond(paginate(filterTasks(query), query))
  },

  /** Count per view for the same non-view filters, for tab badges. */
  countByView(query: Omit<TaskQuery, 'view' | 'offset' | 'limit'> = {}): Promise<Record<TaskView, number>> {
    const base = filterTasks({ ...query, view: undefined })
    const counts = Object.fromEntries(TASK_VIEWS.map((v) => [v, base.filter((t) => inView(t, v)).length])) as Record<TaskView, number>
    return respond(counts)
  },

  /** The one task being worked on right now, if any. */
  active(): Promise<Task | null> {
    return respond(db.tasks.find(isActive) ?? null)
  },

  weekSummary(): Promise<TaskWeekSummary> {
    const since = startOfWeek()
    let plannedHours = 0
    let unplannedHours = 0
    for (const t of db.tasks) {
      for (const e of t.timeLog) {
        if (new Date(e.date).getTime() < since) continue
        if (t.planned) plannedHours += e.hours
        else unplannedHours += e.hours
      }
    }
    const interruptions = db.tasks.filter((t) => !t.planned && new Date(t.createdAt).getTime() >= since).length
    return respond({ plannedHours, unplannedHours, interruptions })
  },

  get(id: string): Promise<Task> {
    return respond(findOrThrow(db.tasks, id, 'Task'))
  },

  create(input: NewTask): Promise<Task> {
    const now = nowIso()
    const task: Task = {
      description: '',
      links: [],
      timeLog: [],
      ...input,
      id: nextId('tsk'),
      key: nextKey(db.tasks.map((t) => t.key), 'TSK'),
      status: 'todo',
      createdAt: now,
      updatedAt: now,
    }
    db.tasks.push(task)
    recordActivity(
      { type: 'task', id: task.id },
      { action: 'created', summary: `Created ${task.key}${task.planned ? '' : ' (unplanned)'}: ${task.title}` },
    )
    return respond(task)
  },

  update(id: string, patch: TaskPatch): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    Object.assign(task, patch)
    touch(task)
    recordActivity({ type: 'task', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ')}` })
    return respond(task)
  },

  /**
   * Start or resume work. Only one task can be active, so switching requires the
   * current one to be paused (with a resume note) first.
   */
  start(id: string): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    const other = db.tasks.find((t) => isActive(t) && t.id !== id)
    if (other) return Promise.reject(new Error(`${other.key} is still active. Pause it with a resume note first.`))
    if (task.status === 'blocked') return Promise.reject(new Error(`${task.key} is blocked. Unblock it first.`))
    const from = task.status
    const resuming = from === 'in_progress'
    task.status = 'in_progress'
    task.pausedAt = undefined
    touch(task)
    recordActivity(
      { type: 'task', id },
      resuming
        ? { action: 'resumed', summary: task.resumeNote ? `Resumed from: ${task.resumeNote}` : 'Resumed' }
        : { action: 'started', from, to: 'in_progress', summary: 'Started work' },
    )
    return respond(task)
  },

  /** Pausing always captures a one-line resume note. */
  pause(id: string, resumeNote: string): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    const note = resumeNote.trim()
    if (!note) return Promise.reject(new Error('A resume note is required to pause a task.'))
    if (task.status !== 'in_progress') return Promise.reject(new Error(`${task.key} is not in progress.`))
    task.resumeNote = note
    task.pausedAt = touch(task)
    recordActivity({ type: 'task', id }, { action: 'paused', summary: `Paused: ${note}` })
    return respond(task)
  },

  block(id: string, input: BlockInput): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    const reason = input.reason.trim()
    if (!reason) return Promise.reject(new Error('A blocked reason is required.'))
    const from = task.status
    task.status = 'blocked'
    task.blockedReason = reason
    task.waitingOn = input.waitingOn?.trim() || task.waitingOn
    if (input.resumeNote?.trim()) task.resumeNote = input.resumeNote.trim()
    task.pausedAt = touch(task)
    recordActivity(
      { type: 'task', id },
      { action: 'blocked', from, to: 'blocked', summary: `Blocked: ${reason}${task.waitingOn ? ` (waiting on ${task.waitingOn})` : ''}` },
    )
    return respond(task)
  },

  /** Back to paused-in-progress if work had started, otherwise to do. Clears the wait. */
  unblock(id: string): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    if (task.status !== 'blocked') return Promise.reject(new Error(`${task.key} is not blocked.`))
    const to: TaskStatus = task.resumeNote || task.timeLog.length ? 'in_progress' : 'todo'
    task.status = to
    task.blockedReason = undefined
    task.waitingOn = undefined
    touch(task)
    recordActivity({ type: 'task', id }, { action: 'unblocked', from: 'blocked', to, summary: 'Unblocked' })
    return respond(task)
  },

  complete(id: string): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    const from = task.status
    task.status = 'done'
    task.blockedReason = undefined
    task.pausedAt = undefined
    task.completedAt = touch(task)
    recordActivity({ type: 'task', id }, { action: 'completed', from, to: 'done', summary: 'Marked done' })
    return respond(task)
  },

  reopen(id: string): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    task.status = 'todo'
    task.completedAt = undefined
    touch(task)
    recordActivity({ type: 'task', id }, { action: 'reopened', from: 'done', to: 'todo', summary: 'Reopened' })
    return respond(task)
  },

  /** Adds hours to today's entry; feeds planned-vs-unplanned. */
  logTime(id: string, hours: number): Promise<Task> {
    const task = findOrThrow(db.tasks, id, 'Task')
    if (!(hours > 0 && hours <= 24)) return Promise.reject(new Error('Hours must be between 0 and 24.'))
    const today = new Date()
    today.setHours(0, 0, 0, 0)
    const key = today.toISOString()
    const entry = task.timeLog.find((e) => new Date(e.date).toDateString() === today.toDateString())
    if (entry) entry.hours += hours
    else task.timeLog.push({ date: key, hours })
    touch(task)
    recordActivity({ type: 'task', id }, { action: 'time_logged', summary: `Logged ${hours} h` })
    return respond(task)
  },
}
