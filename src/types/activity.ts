import type { EntityRef, ISODate } from './common'

export type ActivityAction =
  | 'created'
  | 'updated'
  | 'deleted'
  | 'status_changed'
  | 'commented'
  | 'linked'
  | 'executed'
  | 'paused'
  | 'started'
  | 'resumed'
  | 'blocked'
  | 'unblocked'
  | 'completed'
  | 'time_logged'
  | 'fix_released'
  | 'verified'
  | 'closed'
  | 'reopened'
  | 'signed_off'
  /** Copied in from another browser's records when they were merged into this PC's records. */
  | 'imported'

/** Timeline entry for every change. The basis for traceability across modules. */
export interface ActivityEvent {
  id: string
  at: ISODate
  actor: string
  entity: EntityRef
  action: ActivityAction
  summary: string
  from?: string
  to?: string
  /** Secondary record involved, e.g. the issue an execution raised. */
  related?: EntityRef
}
