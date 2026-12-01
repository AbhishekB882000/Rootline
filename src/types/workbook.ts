import type { TestCase, TestSuite } from './validation'

/** The case fields a workbook row carries. `automated` follows from `automationStatus`. */
export type WorkbookCaseFields = Pick<
  TestCase,
  | 'title'
  | 'objective'
  | 'preconditions'
  | 'steps'
  | 'expected'
  | 'priority'
  | 'regression'
  | 'testType'
  | 'testParameter'
  | 'parameterValue'
  | 'parameterToConfirm'
  | 'testEquipment'
  | 'testInterface'
  | 'standard'
  | 'automationStatus'
  | 'source'
  | 'notes'
  | 'notesToConfirm'
>

/** A result typed into a row: becomes a new run if it differs from the case's latest run. */
export interface WorkbookRun {
  result: 'pass' | 'fail' | 'blocked'
  firmwareVersion: string
  chargerModel: string
  hwRevision: string
  notes?: string
}

export interface WorkbookCase {
  /** Row in the file, for messages. */
  row: number
  /** Case ID; blank means a new case, which gets the next key in its suite. */
  key?: string
  suiteKey?: string
  /** Only the columns the file has: a missing column leaves the field alone, a blank cell clears it. */
  fields: Partial<WorkbookCaseFields>
  run?: WorkbookRun
}

export interface WorkbookSuite {
  key?: string
  fields: Partial<Pick<TestSuite, 'name' | 'description' | 'standard' | 'source'>>
}

export interface WorkbookQuestion {
  number?: number
  related: string
  question: string
  answer?: string
}

/** The Plan sheet of an exported workbook. Dates are YYYY-MM-DD. */
export interface WorkbookPlan {
  key?: string
  name?: string
  release?: string
  product?: string
  targetFirmware?: string
  startDate?: string
  dueDate?: string
}

export interface WorkbookProblem {
  sheet: string
  row: number
  message: string
}

/** A workbook as read from the file. Nothing in the store has changed yet. */
export interface ParsedWorkbook {
  /** First line of the README sheet, when there is one. */
  title?: string
  plan: WorkbookPlan
  suites: WorkbookSuite[]
  cases: WorkbookCase[]
  questions: WorkbookQuestion[]
  problems: WorkbookProblem[]
}
