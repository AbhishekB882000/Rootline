import { useState } from 'react'
import { Link2, Play, RefreshCw } from 'lucide-react'
import { AGENT_DOWNLOAD_URL } from '@/config'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { NOT_STARTED_MESSAGE, startLocalAgent } from '@/services/startAgent'
import { initStore } from '@/services/storeSync'
import { chipFor, launchBlockedMessage } from './agentState'
import { useSync } from './hooks'
import { PairDialog } from './PairDialog'

/** The connection chip with what to do next: Start agent, Retry, Connect this PC, or the update link. */
export function AgentChip() {
  const { agent } = useSync()
  const [pairing, setPairing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notStarted, setNotStarted] = useState(false)
  const chip = chipFor(agent)
  const start = agent.kind === 'not_running'
  // Not running: start it (the installer's rootline-agent:// link), wait for it, then reconnect.
  const retry = async () => {
    setBusy(true)
    setNotStarted(false)
    try {
      if (start && !(await startLocalAgent())) setNotStarted(true)
      await initStore()
    } finally {
      setBusy(false)
    }
  }
  const message = notStarted && start ? NOT_STARTED_MESSAGE : launchBlockedMessage(agent)
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-border bg-surface px-3 py-2" data-testid="agent-chip">
      <Badge tone={chip.tone}>{chip.label}</Badge>
      {message && <span className="text-2xs text-fg-muted">{message}</span>}
      {(agent.kind === 'too_old' || agent.kind === 'not_running' || agent.kind === 'unchecked') && AGENT_DOWNLOAD_URL && (
        <a href={AGENT_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer" className="text-2xs font-medium text-accent-strong hover:underline">
          {agent.kind === 'too_old' ? 'Download the agent' : 'Install the Rootline Agent'}
        </a>
      )}
      <span className="ml-auto flex items-center gap-2">
        {(agent.kind === 'not_paired' || agent.kind === 'unchecked') && (
          <Button size="sm" variant="primary" onClick={() => setPairing(true)}>
            <Link2 className="size-3.5" aria-hidden />
            Connect this PC
          </Button>
        )}
        {agent.kind !== 'connected' && agent.kind !== 'unchecked' && (
          <Button size="sm" variant={start ? 'primary' : undefined} onClick={retry} disabled={busy}>
            {start && !busy ? <Play className="size-3.5" aria-hidden /> : <RefreshCw className={busy ? 'size-3.5 animate-spin' : 'size-3.5'} aria-hidden />}
            {start ? (busy ? 'Starting…' : 'Start agent') : 'Retry'}
          </Button>
        )}
      </span>
      {pairing && <PairDialog onClose={() => setPairing(false)} />}
    </div>
  )
}
