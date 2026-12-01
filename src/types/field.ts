import type { BaseRecord, ChargerConfig, ISODate, Severity } from './common'

export type FieldCaseStatus = 'open' | 'investigating' | 'awaiting_site_visit' | 'monitoring' | 'resolved'

export interface InvestigationStep {
  id: string
  at: ISODate
  text: string
  by: string
}

export interface PendingAction {
  id: string
  text: string
  owner: string
  done: boolean
}

export interface FieldCase extends BaseRecord, ChargerConfig {
  key: string
  title: string
  site: string
  location: string
  customer: string
  chargerSerial: string
  severity: Severity
  status: FieldCaseStatus
  /** Ambient temperature, humidity, grid quality, network coverage, etc. */
  fieldConditions: string[]
  logsCollected: string[]
  observations: string[]
  investigationSteps: InvestigationStep[]
  suspectedCause?: string
  resolution?: string
  pendingActions: PendingAction[]
  reportedAt: ISODate
}
