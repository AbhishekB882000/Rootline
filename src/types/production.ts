import type { BaseRecord, ChargerConfig, ISODate, Severity } from './common'

export type ProductionCaseStatus = 'open' | 'containment' | 'corrective_action' | 'monitoring' | 'closed'

export interface ProductionCase extends BaseRecord, ChargerConfig {
  key: string
  title: string
  line: string
  station: string
  /** Failure record as observed on the line. */
  failureDescription: string
  failedUnits: number
  testedUnits: number
  batch: string
  severity: Severity
  status: ProductionCaseStatus
  /** Occurrences per week, oldest first, for recurrence tracking. */
  recurrence: { weekOf: ISODate; count: number }[]
  containment?: string
  correctiveAction?: string
  firstSeenAt: ISODate
}
