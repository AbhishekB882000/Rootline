/** ISO-8601 timestamp or date string (e.g. "2026-10-27T09:30:00.000Z"). */
export type ISODate = string

export type Priority = 'critical' | 'high' | 'medium' | 'low'

export type Severity = 'critical' | 'major' | 'minor'

/** Every linkable record type. Used by EntityRef, links and the activity timeline. */
export type EntityType =
  | 'task'
  | 'issue'
  | 'test_plan'
  | 'test_suite'
  | 'test_case'
  | 'test_execution'
  | 'field_case'
  | 'production_case'
  | 'knowledge'
  | 'tool'
  | 'automation_script'

/** Pointer to another record. Records link to each other instead of embedding copies. */
export interface EntityRef {
  type: EntityType
  id: string
}

/** Hardware/firmware context, shared by issues, executions and field/production cases. */
export interface ChargerConfig {
  /** Product line, e.g. "Harmony Direct" (DC) or "SpinAir" (AC). */
  product: string
  chargerModel: string
  hwRevision: string
  firmwareVersion: string
}

/** Base fields every stored record carries. */
export interface BaseRecord {
  id: string
  createdAt: ISODate
  updatedAt: ISODate
  links: EntityRef[]
}
