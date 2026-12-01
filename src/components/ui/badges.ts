import type {
  AutomationRunResult,
  AutomationStatus,
  ExecutionResult,
  FieldCaseStatus,
  IssueSource,
  IssueStatus,
  KnowledgeType,
  Priority,
  ProductionCaseStatus,
  Severity,
  TaskCategory,
  TaskStatus,
  TestPlanStatus,
  TestType,
  ToolCategory,
  ToolIntegration,
} from '@/types'
import type { Tone } from './tone'

export interface BadgeSpec {
  label: string
  tone: Tone
}

/** Single source of truth for how every status/priority value looks, across all modules. */
export const ISSUE_STATUS: Record<IssueStatus, BadgeSpec> = {
  new: { label: 'New', tone: 'info' },
  investigating: { label: 'Investigating', tone: 'violet' },
  fix_pending: { label: 'Fix pending', tone: 'warning' },
  fix_available: { label: 'Fix available', tone: 'accent' },
  verifying: { label: 'Verifying', tone: 'accent' },
  closed: { label: 'Closed', tone: 'success' },
  reopened: { label: 'Reopened', tone: 'danger' },
}

export const TASK_STATUS: Record<TaskStatus, BadgeSpec> = {
  todo: { label: 'To do', tone: 'neutral' },
  in_progress: { label: 'In progress', tone: 'info' },
  blocked: { label: 'Blocked', tone: 'danger' },
  done: { label: 'Done', tone: 'success' },
}

export const EXECUTION_RESULT: Record<ExecutionResult, BadgeSpec> = {
  pass: { label: 'Pass', tone: 'success' },
  fail: { label: 'Fail', tone: 'danger' },
  blocked: { label: 'Blocked', tone: 'major' },
  not_executed: { label: 'Not run', tone: 'neutral' },
}

export const PLAN_STATUS: Record<TestPlanStatus, BadgeSpec> = {
  draft: { label: 'Draft', tone: 'neutral' },
  active: { label: 'Active', tone: 'info' },
  signed_off: { label: 'Signed off', tone: 'success' },
  archived: { label: 'Archived', tone: 'neutral' },
}

export const TEST_TYPE: Record<TestType, BadgeSpec> = {
  hil: { label: 'HIL', tone: 'accent' },
  software: { label: 'Software', tone: 'info' },
  lab: { label: 'Lab', tone: 'violet' },
}

export const AUTOMATION_STATUS: Record<AutomationStatus, BadgeSpec> = {
  planned: { label: 'Planned', tone: 'neutral' },
  in_progress: { label: 'In progress', tone: 'info' },
  automated: { label: 'Automated', tone: 'success' },
  manual: { label: 'Manual', tone: 'neutral' },
}

export const FIELD_STATUS: Record<FieldCaseStatus, BadgeSpec> = {
  open: { label: 'Open', tone: 'info' },
  investigating: { label: 'Investigating', tone: 'violet' },
  awaiting_site_visit: { label: 'Awaiting visit', tone: 'warning' },
  monitoring: { label: 'Monitoring', tone: 'accent' },
  resolved: { label: 'Resolved', tone: 'success' },
}

export const PRODUCTION_STATUS: Record<ProductionCaseStatus, BadgeSpec> = {
  open: { label: 'Open', tone: 'info' },
  containment: { label: 'Containment', tone: 'major' },
  corrective_action: { label: 'Corrective action', tone: 'warning' },
  monitoring: { label: 'Monitoring', tone: 'accent' },
  closed: { label: 'Closed', tone: 'success' },
}

export const SEVERITY: Record<Severity, BadgeSpec> = {
  critical: { label: 'Critical', tone: 'danger' },
  major: { label: 'Major', tone: 'major' },
  minor: { label: 'Minor', tone: 'warning' },
}

export const PRIORITY: Record<Priority, BadgeSpec> = {
  critical: { label: 'P1 Critical', tone: 'danger' },
  high: { label: 'P2 High', tone: 'major' },
  medium: { label: 'P3 Medium', tone: 'info' },
  low: { label: 'P4 Low', tone: 'neutral' },
}

export const ISSUE_SOURCE: Record<IssueSource, BadgeSpec> = {
  validation: { label: 'Validation', tone: 'accent' },
  production: { label: 'Production', tone: 'violet' },
  field: { label: 'Field', tone: 'info' },
  other: { label: 'Other', tone: 'neutral' },
}

export const TASK_CATEGORY: Record<TaskCategory, BadgeSpec> = {
  validation: { label: 'Validation', tone: 'accent' },
  production: { label: 'Production', tone: 'violet' },
  field: { label: 'Field', tone: 'info' },
  debugging: { label: 'Debugging', tone: 'major' },
  automation: { label: 'Automation', tone: 'success' },
  learning: { label: 'Learning', tone: 'neutral' },
}

export const TOOL_CATEGORY: Record<ToolCategory, BadgeSpec> = {
  test_automation: { label: 'Test automation', tone: 'success' },
  protocol: { label: 'Protocol', tone: 'accent' },
  logging: { label: 'Logging', tone: 'info' },
  flashing: { label: 'Flashing', tone: 'violet' },
  analysis: { label: 'Analysis', tone: 'info' },
  test_equipment: { label: 'Test equipment', tone: 'neutral' },
  production: { label: 'Production', tone: 'violet' },
}

/** Documented = how-to only; integrated = the portal can launch it. */
export const TOOL_INTEGRATION: Record<ToolIntegration, BadgeSpec> = {
  documented: { label: 'Documented', tone: 'neutral' },
  integrated: { label: 'Integrated', tone: 'success' },
}

export const AUTOMATION_RESULT: Record<AutomationRunResult, BadgeSpec> = {
  pass: { label: 'Pass', tone: 'success' },
  fail: { label: 'Fail', tone: 'danger' },
  error: { label: 'Error', tone: 'major' },
}

/** Planned vs unplanned (interrupt) work. Keyed by the string form of Task.planned. */
export const WORK_KIND: Record<'planned' | 'unplanned', BadgeSpec> = {
  planned: { label: 'Planned', tone: 'neutral' },
  unplanned: { label: 'Unplanned', tone: 'major' },
}

export const workKind = (planned: boolean): BadgeSpec => WORK_KIND[planned ? 'planned' : 'unplanned']

export const KNOWLEDGE_TYPE: Record<KnowledgeType, BadgeSpec> = {
  rca: { label: 'RCA', tone: 'violet' },
  known_issue: { label: 'Known issue', tone: 'major' },
  troubleshooting: { label: 'Troubleshooting', tone: 'info' },
  firmware_behavior: { label: 'FW behaviour', tone: 'accent' },
  procedure: { label: 'Procedure', tone: 'neutral' },
  tool_guide: { label: 'Tool guide', tone: 'neutral' },
  lesson: { label: 'Lesson', tone: 'success' },
}

/** Select options from a badge map, e.g. optionsFrom(SEVERITY). */
export function optionsFrom<K extends string>(map: Record<K, BadgeSpec>): { value: K; label: string }[] {
  return (Object.keys(map) as K[]).map((value) => ({ value, label: map[value].label }))
}

const ALL_STATUS: Record<string, BadgeSpec> = {
  ...PLAN_STATUS,
  ...FIELD_STATUS,
  ...PRODUCTION_STATUS,
  ...EXECUTION_RESULT,
  ...TASK_STATUS,
  ...ISSUE_STATUS,
  ...KNOWLEDGE_TYPE,
}

/** Best-effort lookup for a raw status string from any record type (e.g. linked records). */
export function anyStatus(value: string): BadgeSpec {
  return ALL_STATUS[value] ?? { label: value.replace(/_/g, ' '), tone: 'neutral' }
}
