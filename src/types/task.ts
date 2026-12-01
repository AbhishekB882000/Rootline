import type { BaseRecord, ISODate, Priority } from './common'

export type TaskCategory = 'validation' | 'production' | 'field' | 'debugging' | 'automation' | 'learning'

export type TaskStatus = 'todo' | 'in_progress' | 'blocked' | 'done'

export interface Task extends BaseRecord {
  key: string
  title: string
  description: string
  category: TaskCategory
  priority: Priority
  status: TaskStatus
  /** false = unplanned work that interrupted the plan. */
  planned: boolean
  dueDate?: ISODate
  /** One line on where work stopped, captured when the task is paused. */
  resumeNote?: string
  /** When the resume note was last written. */
  pausedAt?: ISODate
  blockedReason?: string
  /** Team or person this task is waiting on. */
  waitingOn?: string
  completedAt?: ISODate
  /** Hours spent per day; feeds the planned-vs-unplanned view. */
  timeLog: TimeLogEntry[]
}

export interface TimeLogEntry {
  date: ISODate
  hours: number
}
