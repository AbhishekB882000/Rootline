import type { BaseRecord, ISODate } from './common'

/** documented = how-to only; integrated = the portal can start its launcher (server/toolLauncher.ts). */
export type ToolIntegration = 'documented' | 'integrated'

export type ToolCategory = 'test_automation' | 'protocol' | 'logging' | 'flashing' | 'analysis' | 'test_equipment' | 'production'

export interface Tool extends BaseRecord {
  name: string
  category: ToolCategory
  purpose: string
  usage: string
  integration: ToolIntegration
  /** Where to get it or open it (path, URL, share). */
  location: string
  quickAccess: boolean
  /** Script or executable that starts the tool, e.g. a .bat launcher. */
  launcher?: string
  /** Web UI address while the tool is running, e.g. a local dashboard. */
  url?: string
  /** Kept but not shown in Test Automation or Quick Tools (still listed in Tools & Utilities). */
  hidden?: boolean
}

export type AutomationRunResult = 'pass' | 'fail' | 'error'

export interface AutomationRun {
  id: string
  startedAt: ISODate
  durationSec: number
  firmwareVersion: string
  result: AutomationRunResult
  passed: number
  failed: number
  notes?: string
}

export interface AutomationScript extends BaseRecord {
  key: string
  name: string
  description: string
  framework: string
  repoPath: string
  /** Test cases this script covers. */
  caseIds: string[]
  scenarios: string[]
  runs: AutomationRun[]
}
