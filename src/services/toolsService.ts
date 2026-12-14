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
  WriteBlockedError,
} from './db'
import { agentClient, type AgentTool } from './agentClient'

export type ToolInput = Pick<Tool, 'name' | 'category' | 'purpose' | 'usage' | 'integration' | 'location' | 'quickAccess' | 'launcher' | 'url'>

export type NewAutomationScript = Pick<AutomationScript, 'name' | 'description' | 'framework' | 'repoPath' | 'caseIds' | 'scenarios'>

export interface LaunchResult {
  pid: number
}

/** Shipped in the project folder (src/data/seed.ts builtInTools). */
export { isBuiltInTool }

/**
 * Launch goes through the Rootline agent, which only starts tools listed in Test_Automation\\tools.json
 * (by id, never a path from the browser). Those are the built-in tools; tools added in the portal
 * are documented only.
 */
export function canLaunch(tool: Tool): boolean {
  return tool.integration === 'integrated' && isBuiltInTool(tool.id)
}

/** The agent's tool for a portal tool (tools.json portalId), or undefined. */
export function agentToolFor(tool: Pick<Tool, 'id'>, agentTools: AgentTool[] | undefined): AgentTool | undefined {
  return agentTools?.find((t) => t.portalId === tool.id)
}

/** Launch is also allowed while records are read-only (a tool needs no data folder to open, D6): the activity entry is then skipped. */
function noteActivity(id: string, summary: string): void {
  try {
    recordActivity({ type: 'tool', id }, { action: 'executed', summary })
  } catch (err) {
    if (!(err instanceof WriteBlockedError)) throw err
  }
}

async function agentIdFor(id: string): Promise<string> {
  const tool = findOrThrow(db.tools, id, 'Tool')
  if (!canLaunch(tool)) throw new Error('Only the Rootline tools in Test_Automation can be started from the portal. Start this one from its own folder.')
  const match = agentToolFor(tool, await agentClient.tools())
  if (!match) throw new Error(`${tool.name} is not in Test_Automation\\tools.json on this PC. Update the Rootline package on this PC.`)
  return match.id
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

  /** The agent's view of the tools on this PC (installed, running, url). */
  agentTools(): Promise<AgentTool[]> {
    return agentClient.tools()
  },

  /** Starts the tool on this PC through the agent, in its own window. AlreadyRunning carries its url. */
  async launch(id: string): Promise<LaunchResult> {
    const r = await agentClient.launch(await agentIdFor(id))
    noteActivity(id, `Launched on this PC (pid ${r.pid})`)
    return { pid: r.pid }
  },

  /** Stops the tool: its own shutdown first, a forced stop after 10 s. */
  async stop(id: string): Promise<{ method: string }> {
    const r = await agentClient.stop(await agentIdFor(id))
    noteActivity(id, `Stopped (${r.method.replace('_', ' ')})`)
    return { method: r.method }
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
