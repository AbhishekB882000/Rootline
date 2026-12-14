import { useSyncExternalStore } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { FolderOpen, History } from 'lucide-react'
import { agentClient } from '@/services/agentClient'
import { sessionHistory } from '@/lib/sessionHistory'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import type { Tone } from '@/components/ui/tone'
import { formatDateTime } from '@/lib/format'
import { useSync } from './hooks'

const STATUS_TONE: Record<string, Tone> = { running: 'info', completed: 'success', failed: 'danger', aborted: 'warning' }

/** The last two test sessions on this PC, newest first, read from the data folder by the agent. */
export function RecentSessions() {
  const { agent } = useSync()
  const ready = agent.kind === 'connected' && agent.dataRootSet && agent.dataRootOk
  const items = useSyncExternalStore(sessionHistory.subscribe, () => sessionHistory.items())
  const { error } = useQuery({
    queryKey: ['agent', 'sessions'],
    queryFn: async () => {
      const list = await agentClient.sessions(2)
      sessionHistory.replace(list)
      return list
    },
    enabled: ready,
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
  })
  const open = useMutation({ mutationFn: (id: string) => agentClient.openSession(id) })

  return (
    <Panel title="Recent sessions" info="The last two test sessions on this PC, from the data folder">
      {!items.length && <EmptyState message={ready ? 'No sessions yet. Start a test in any tool.' : 'Sessions show here when the agent is connected and the data folder is set.'} icon={History} />}
      {error && <p className="mb-2 text-2xs text-danger-ink">{(error as Error).message}</p>}
      <ul className="divide-y divide-border">
        {items.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center gap-2 py-2 first:pt-0 last:pb-0">
            <span className="w-20 shrink-0 font-mono text-2xs font-semibold text-fg">{s.tool}</span>
            <span className="min-w-0 flex-1 truncate text-xs text-fg" title={s.dir}>
              {s.device}
            </span>
            <span className="text-2xs text-fg-muted">{formatDateTime(s.start)}</span>
            <Badge tone={STATUS_TONE[s.status] ?? 'neutral'}>{s.status}</Badge>
            <Button size="sm" disabled={!ready || open.isPending} title={s.dir} onClick={() => open.mutate(s.id)}>
              <FolderOpen className="size-3.5" aria-hidden />
              Open folder
            </Button>
          </li>
        ))}
      </ul>
      {open.isError && <p className="mt-2 text-2xs text-danger-ink">{open.error.message}</p>}
    </Panel>
  )
}
