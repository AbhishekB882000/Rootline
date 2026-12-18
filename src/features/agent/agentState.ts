import type { Tone } from '@/components/ui/tone'
import { refusedMessage, type AgentState } from '@/services/agentClient'
import { BLOCKED_MESSAGE, NOT_RUNNING_MESSAGE } from '@/services/storeSync'

export function chipFor(a: AgentState): { tone: Tone; label: string } {
  switch (a.kind) {
    case 'unchecked':
      return { tone: 'neutral', label: 'No agent connected' }
    case 'not_running':
      return { tone: 'neutral', label: 'Agent not running' }
    case 'not_paired':
      return { tone: 'warning', label: 'Not connected' }
    case 'too_old':
      return { tone: 'warning', label: 'Update needed' }
    case 'blocked':
      return { tone: 'danger', label: 'Browser blocked' }
    case 'refused':
      return { tone: 'danger', label: 'Agent refuses this page' }
    case 'connected':
      return { tone: 'success', label: `Connected to ${a.host} · agent v${a.version}` }
  }
}

/** Why Launch is disabled in this agent state, or null when it can be used. */
export function launchBlockedMessage(a: AgentState): string | null {
  switch (a.kind) {
    case 'unchecked':
      return 'To launch tools on this PC, install the Rootline Agent, then click "Connect this PC".'
    case 'not_running':
      return NOT_RUNNING_MESSAGE
    case 'not_paired':
      return 'Connect this PC first: click "Connect this PC" and type the code from the Rootline Agent window.'
    case 'too_old':
      return `Update the Rootline agent (have v${a.have}, need ≥ v${a.need}).`
    case 'blocked':
      return BLOCKED_MESSAGE
    case 'refused':
      return refusedMessage(a.origin)
    case 'connected':
      return null
  }
}
