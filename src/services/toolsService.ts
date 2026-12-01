import type { AutomationRun, AutomationScript, Tool, ToolCategory, ToolIntegration } from '@/types'
import {
  addBacklinks,
  db,
  findOrThrow,
  forgetBuiltInTool,
  isBuiltInTool,
  matchesText,
  nextId,
  nextKey,
  nowIso,
  recordActivity,
  recordCollections,
  removedBuiltInTools,
  respond,
  restoreBuiltInTools,
} from './db'

export type ToolInput = Pick<Tool, 'name' | 'category' | 'purpose' | 'usage' | 'integration' | 'location' | 'quickAccess' | 'launcher' | 'url'>

export type NewAutomationScript = Pick<AutomationScript, 'name' | 'description' | 'framework' | 'repoPath' | 'caseIds' | 'scenarios'>

/** Served by the local portal server (server/toolLauncher.ts). */
const LAUNCH_ENDPOINT = '/api/tools/launch'

export interface LaunchResult {
  /** Resolved launcher file that was started. */
  path: string
}

/** Shipped in the project folder (src/data/seed.ts builtInTools). */
export { isBuiltInTool }

export function canLaunch(tool: Tool): boolean {
  return tool.integration === 'integrated' && Boolean(tool.launcher?.trim())
}

export interface ToolQuery {
  category?: ToolCategory
  integration?: ToolIntegration
  quickAccess?: boolean
  /** true = only hidden tools, false = only shown ones, undefined = both. */
  hidden?: boolean
  search?: string
}

export const toolsService = {
  list(query: ToolQuery = {}): Promise<Tool[]> {
    return respond(
      db.tools
        .filter((t) => !query.category || t.category === query.category)
        .filter((t) => !query.integration || t.integration === query.integration)
        .filter((t) => query.quickAccess === undefined || t.quickAccess === query.quickAccess)
        .filter((t) => query.hidden === undefined || Boolean(t.hidden) === query.hidden)
        .filter((t) => matchesText(query.search, t.name, t.purpose, t.usage, t.location))
        .sort((a, b) => Number(b.quickAccess) - Number(a.quickAccess) || a.name.localeCompare(b.name)),
    )
  },

  get(id: string): Promise<Tool> {
    return respond(findOrThrow(db.tools, id, 'Tool'))
  },

  create(input: ToolInput): Promise<Tool> {
    const now = nowIso()
    const tool: Tool = { ...input, id: nextId('tool'), createdAt: now, updatedAt: now, links: [] }
    db.tools.push(tool)
    recordActivity({ type: 'tool', id: tool.id }, { action: 'created', summary: `Added tool ${tool.name}` })
    return respond(tool)
  },

  update(id: string, patch: Partial<ToolInput>): Promise<Tool> {
    const tool = findOrThrow(db.tools, id, 'Tool')
    Object.assign(tool, patch, { updatedAt: nowIso() })
    recordActivity({ type: 'tool', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ')}` })
    return respond(tool)
  },

  /** Pin/unpin a tool to Quick Tools on the dashboard. */
  toggleQuickAccess(id: string): Promise<Tool> {
    const tool = findOrThrow(db.tools, id, 'Tool')
    tool.quickAccess = !tool.quickAccess
    tool.updatedAt = nowIso()
    recordActivity({ type: 'tool', id }, { action: 'updated', summary: tool.quickAccess ? 'Pinned to Quick Tools' : 'Removed from Quick Tools' })
    return respond(tool)
  },

  /** Hides a tool from Test Automation and Quick Tools, or shows it again. Nothing is lost. */
  setHidden(id: string, hidden: boolean): Promise<Tool> {
    const tool = findOrThrow(db.tools, id, 'Tool')
    tool.hidden = hidden
    tool.updatedAt = nowIso()
    recordActivity({ type: 'tool', id }, { action: 'updated', summary: hidden ? 'Hidden from Test Automation and Quick Tools' : 'Shown again' })
    return respond(tool)
  },

  /**
   * Deletes a tool. Records linked to it keep everything but the link. A built-in tool stays gone
   * (also after erase or restore) until it is brought back with restoreBuiltIns().
   */
  remove(id: string): Promise<void> {
    const tool = findOrThrow(db.tools, id, 'Tool')
    db.tools = db.tools.filter((t) => t.id !== id)
    const now = nowIso()
    for (const [type, records] of recordCollections()) {
      for (const record of records) {
        if (!record.links.some((l) => l.type === 'tool' && l.id === id)) continue
        record.links = record.links.filter((l) => !(l.type === 'tool' && l.id === id))
        record.updatedAt = now
        recordActivity({ type, id: record.id }, { action: 'updated', summary: `Linked tool ${tool.name} deleted` })
      }
    }
    if (isBuiltInTool(id)) forgetBuiltInTool(id)
    recordActivity({ type: 'tool', id }, { action: 'deleted', summary: `Deleted tool ${tool.name}` })
    return respond(undefined)
  },

  /** Names of deleted built-in tools (the ones shipped in the project folder). */
  removedBuiltIns(): Promise<string[]> {
    return respond(removedBuiltInTools())
  },

  /** Brings deleted built-in tools back. */
  restoreBuiltIns(): Promise<string[]> {
    const names = restoreBuiltInTools()
    for (const t of db.tools.filter((tool) => isBuiltInTool(tool.id) && names.includes(tool.name))) {
      recordActivity({ type: 'tool', id: t.id }, { action: 'created', summary: `Restored built-in tool ${t.name}` })
    }
    return respond(names)
  },

  /** Starts an integrated tool's launcher on this PC, in its own window. */
  async launch(id: string): Promise<LaunchResult> {
    const tool = findOrThrow(db.tools, id, 'Tool')
    if (!canLaunch(tool)) throw new Error('Set Integration to Integrated and add a launcher to start this tool from the portal')
    let res: Response
    try {
      res = await fetch(LAUNCH_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ launcher: tool.launcher, location: tool.location }),
      })
    } catch {
      throw new Error('Portal server not reachable. Start the portal with Rootline.bat')
    }
    const body = (await res.json().catch(() => ({}))) as { path?: string; error?: string }
    if (!res.ok || !body.path) throw new Error(body.error ?? 'Launching needs the portal running on this PC (Rootline.bat)')
    recordActivity({ type: 'tool', id }, { action: 'executed', summary: `Launched ${body.path}` })
    return { path: body.path }
  },
}

export interface AutomationSummary {
  scripts: number
  /** Test cases with an automation script, out of all cases. */
  automatedCases: number
  /** 0 when there are no test cases yet. */
  totalCases: number
  runsLast7d: number
  /** Scripts whose latest run did not pass. */
  failingScripts: number
}

export interface AutomationRow {
  script: AutomationScript
  /** Pass share of the last up-to-10 runs (0–1). */
  stability: number
}

export const automationService = {
  list(search?: string): Promise<AutomationRow[]> {
    const rows = db.automationScripts
      .filter((s) => matchesText(search, s.key, s.name, s.description, s.framework, ...s.scenarios))
      .map((script) => {
        const recent = script.runs.slice(-10)
        return { script, stability: recent.length ? recent.filter((r) => r.result === 'pass').length / recent.length : 0 }
      })
      .sort((a, b) => (b.script.runs.at(-1)?.startedAt ?? '').localeCompare(a.script.runs.at(-1)?.startedAt ?? ''))
    return respond(rows)
  },

  summary(): Promise<AutomationSummary> {
    const since = Date.now() - 7 * 86_400_000
    return respond({
      scripts: db.automationScripts.length,
      automatedCases: db.testCases.filter((c) => c.automated).length,
      totalCases: db.testCases.length,
      runsLast7d: db.automationScripts.flatMap((s) => s.runs).filter((r) => new Date(r.startedAt).getTime() >= since).length,
      failingScripts: db.automationScripts.filter((s) => {
        const last = s.runs.at(-1)
        return last !== undefined && last.result !== 'pass'
      }).length,
    })
  },

  get(id: string): Promise<AutomationScript> {
    return respond(findOrThrow(db.automationScripts, id, 'Automation script'))
  },

  /** Registers a script; the test cases it covers are marked automated and linked to it. */
  create(input: NewAutomationScript): Promise<AutomationScript> {
    const now = nowIso()
    const script: AutomationScript = {
      ...input,
      id: nextId('as'),
      key: nextKey(db.automationScripts.map((s) => s.key), 'AUT', 2),
      runs: [],
      createdAt: now,
      updatedAt: now,
      links: input.caseIds.map((id) => ({ type: 'test_case' as const, id })),
    }
    db.automationScripts.push(script)
    for (const c of db.testCases.filter((tc) => input.caseIds.includes(tc.id))) {
      c.automated = true
      c.automationStatus = 'automated'
      c.automationScriptId = script.id
    }
    addBacklinks({ type: 'automation_script', id: script.id }, script.links)
    recordActivity({ type: 'automation_script', id: script.id }, { action: 'created', summary: `Registered ${script.key}: ${script.name}` })
    return respond(script)
  },

  /** Records a run done outside the portal (until scripts can be launched from here). */
  logRun(id: string, run: Omit<AutomationRun, 'id'>): Promise<AutomationScript> {
    const script = findOrThrow(db.automationScripts, id, 'Automation script')
    script.runs.push({ ...run, id: nextId('run') })
    script.runs.sort((a, b) => a.startedAt.localeCompare(b.startedAt))
    script.updatedAt = nowIso()
    recordActivity(
      { type: 'automation_script', id },
      { action: 'executed', to: run.result, summary: `Run on FW ${run.firmwareVersion}: ${run.result} (${run.passed} passed, ${run.failed} failed)` },
    )
    return respond(script)
  },
}
