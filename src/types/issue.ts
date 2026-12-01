import type { BaseRecord, ChargerConfig, ISODate, Priority, Severity } from './common'

export type IssueSource = 'validation' | 'production' | 'field' | 'other'

export type IssueStatus = 'new' | 'investigating' | 'fix_pending' | 'fix_available' | 'verifying' | 'closed' | 'reopened'

export type EvidenceKind = 'log' | 'screenshot' | 'trace' | 'capture' | 'photo' | 'report'

export interface Evidence {
  id: string
  kind: EvidenceKind
  name: string
  note?: string
  addedAt: ISODate
}

export interface IssueAction {
  id: string
  text: string
  owner: string
  done: boolean
  dueDate?: ISODate
}

export type VerificationOutcome = 'pass' | 'fail' | 'partial'

export interface VerificationResult {
  outcome: VerificationOutcome
  firmwareVersion: string
  notes: string
  verifiedAt: ISODate
}

/** One entity for bugs from every source. Production and Field views are filtered lenses on this. */
export interface Issue extends BaseRecord, ChargerConfig {
  key: string
  title: string
  description: string
  source: IssueSource
  reproSteps: string[]
  expected: string
  actual: string
  evidence: Evidence[]
  severity: Severity
  priority: Priority
  /** Who/what is affected, e.g. "All 120 kW units on FW 2.4.0 (≈340 sites)". */
  impact: string
  rootCause?: string
  owner: string
  actions: IssueAction[]
  /** Firmware version that contains the fix. */
  fixVersion?: string
  verification?: VerificationResult
  status: IssueStatus
  closedAt?: ISODate
  tags: string[]
}
