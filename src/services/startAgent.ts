import { agentClient, type AgentState } from './agentClient'

/**
 * The link the installer registers (installer/Rootline.iss [Registry]): Windows starts the agent,
 * minimized. The browser asks "Open Rootline Agent?" the first time. Nothing in the link is passed
 * on, so a page can only start the agent, never run anything else or skip pairing.
 */
export const START_AGENT_LINK = 'rootline-agent://start'

export interface StartOptions {
  open?: (url: string) => void
  health?: () => Promise<AgentState>
  sleep?: (ms: number) => Promise<void>
  timeoutMs?: number
  everyMs?: number
}

/**
 * Asks Windows to start the agent, then waits until it answers. Resolves with the agent state, or
 * null if nothing answered in time (not installed with this link, or the user said no to the browser).
 */
export async function startLocalAgent(o: StartOptions = {}): Promise<AgentState | null> {
  const open = o.open ?? ((url: string) => window.location.assign(url))
  const health = o.health ?? (() => agentClient.health())
  const sleep = o.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)))
  const timeoutMs = o.timeoutMs ?? 30_000
  const everyMs = o.everyMs ?? 1_500
  open(START_AGENT_LINK)
  for (let waited = 0; waited < timeoutMs; waited += everyMs) {
    await sleep(everyMs)
    const s = await health()
    if (s.kind !== 'not_running') return s
  }
  return null
}

export const NOT_STARTED_MESSAGE =
  'The agent did not start. If the browser asked to open Rootline Agent, allow it. Otherwise start "Rootline Agent" from the Start menu, or install the latest Rootline Agent (the Start agent button needs version 1.0.0-rc.6 or newer).'
