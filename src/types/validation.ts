import type { BaseRecord, ChargerConfig, ISODate, Priority } from './common'

export type TestPlanStatus = 'draft' | 'active' | 'signed_off' | 'archived'

export interface TestPlan extends BaseRecord {
  key: string
  name: string
  /** Release this plan validates, e.g. "Harmony Direct FW 2.4.1". */
  release: string
  product: string
  targetFirmware: string
  status: TestPlanStatus
  startDate: ISODate
  dueDate: ISODate
  suiteIds: string[]
  signedOffBy?: string
  signedOffAt?: ISODate
  /** Things to settle before the limits can be trusted. Comes from the workbook's Open Questions sheet. */
  questions?: PlanQuestion[]
}

export interface PlanQuestion {
  id: string
  /** The "#" in the workbook; matches a row back to this question on re-import. */
  number: number
  /** What it concerns, e.g. "S01-TC004 / TC008". */
  related: string
  question: string
  answer?: string
}

export interface TestSuite extends BaseRecord {
  key: string
  name: string
  description: string
  planId: string
  caseIds: string[]
  /** Standard or spec the suite verifies, e.g. "IEC 61851-1 Annex A". */
  standard?: string
  /** Where the suite came from, e.g. "Page 1" of the notes. */
  source?: string
}

/** HIL = automatable on the fixture; software = without fixture HW (OCPP, app, cloud); lab = type/certification or manual. */
export type TestType = 'hil' | 'software' | 'lab'

export type AutomationStatus = 'planned' | 'in_progress' | 'automated' | 'manual'

export interface TestCase extends BaseRecord {
  key: string
  title: string
  suiteId: string
  objective: string
  preconditions: string[]
  steps: string[]
  expected: string
  priority: Priority
  /** Part of the regression set re-run for every release. */
  regression: boolean
  automated: boolean
  automationScriptId?: string
  testType?: TestType
  testParameter?: string
  parameterValue?: string
  /** The value is a placeholder: take the limit from the product spec or standard. Yellow in the workbook. */
  parameterToConfirm?: boolean
  testEquipment?: string
  /** Interface under test, e.g. CP, RS485, OCPP. */
  testInterface?: string
  standard?: string
  automationStatus?: AutomationStatus
  source?: string
  notes?: string
  /** The note is an assumption still to confirm. Yellow in the workbook. */
  notesToConfirm?: boolean
}

export type ExecutionResult = 'pass' | 'fail' | 'blocked' | 'not_executed'

/** One run of a test case against a specific firmware + hardware configuration. */
export interface TestExecution extends BaseRecord, ChargerConfig {
  key: string
  caseId: string
  planId: string
  result: ExecutionResult
  executedBy: string
  executedAt?: ISODate
  /** Present when the run was a retest of a fix. */
  retestOfIssueId?: string
  notes?: string
  /** Issue raised from this execution, if it failed. */
  issueId?: string
}
