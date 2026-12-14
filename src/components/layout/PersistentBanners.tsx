import { useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Download, FileWarning, HardDrive, Lock, RefreshCw } from 'lucide-react'
import { AGENT_DOWNLOAD_URL } from '@/config'
import { Button } from '@/components/ui/Button'
import { downloadBackup } from '@/lib/backup'
import { cn } from '@/lib/cn'
import { agentClient } from '@/services/agentClient'
import { flush, initStore } from '@/services/storeSync'
import { useSync } from '@/features/agent/hooks'

/** One banner. It stays while its condition is true; there is no close button (B9-001). */
export function PersistentBanner({ tone, icon, children, actions }: { tone: 'danger' | 'warning'; icon: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <div role={tone === 'danger' ? 'alert' : 'status'} className={cn('flex flex-wrap items-center gap-2 border-b px-4 py-2 text-xs', tone === 'danger' ? 'border-danger bg-danger-soft text-danger-ink' : 'border-warning bg-warning-soft text-warning-ink')}>
      <span className="shrink-0">{icon}</span>
      <span className="min-w-0 flex-1 font-medium">{children}</span>
      {actions && <span className="flex shrink-0 items-center gap-2">{actions}</span>}
    </div>
  )
}

function useBusy() {
  const [busy, setBusy] = useState(false)
  const run = (fn: () => Promise<unknown>) => async () => {
    setBusy(true)
    try {
      await fn()
    } finally {
      setBusy(false)
    }
  }
  return { busy, run }
}

/** NOT SAVED, read-only, conflict, data folder unavailable, agent too old: stacked under the top bar. */
export function PersistentBanners() {
  const s = useSync()
  const { busy, run } = useBusy()
  const rootUnavailable = s.agent.kind === 'connected' && s.agent.dataRootSet && !s.agent.dataRootOk
  const configErrors = s.agent.kind === 'connected' ? s.agent.configErrors : []
  const { data: root } = useQuery({ queryKey: ['agent', 'data-root'], queryFn: () => agentClient.dataRoot(), enabled: rootUnavailable })
  const exportButton = (
    <Button size="sm" onClick={() => void downloadBackup()}>
      <Download className="size-3.5" aria-hidden />
      Export backup now
    </Button>
  )
  const retry = (
    <Button size="sm" disabled={busy} onClick={run(initStore)}>
      <RefreshCw className={cn('size-3.5', busy && 'animate-spin')} aria-hidden />
      Retry
    </Button>
  )
  return (
    <>
      {s.saveError && (
        <PersistentBanner
          tone="danger"
          icon={<AlertTriangle className="size-4" aria-hidden />}
          actions={
            <>
              <Button size="sm" disabled={busy} onClick={run(flush)}>
                <RefreshCw className={cn('size-3.5', busy && 'animate-spin')} aria-hidden />
                Retry save
              </Button>
              {exportButton}
            </>
          }
        >
          NOT SAVED: {s.saveError.message} {s.saveError.fix} Changes are blocked until the save works.
        </PersistentBanner>
      )}
      {s.conflict && (
        <PersistentBanner tone="danger" icon={<AlertTriangle className="size-4" aria-hidden />} actions={<><Button size="sm" onClick={() => window.location.reload()}>Reload</Button>{exportButton}</>}>
          This record was changed in another tab or window. Reload to see the latest.
        </PersistentBanner>
      )}
      {configErrors.length > 0 && (
        <PersistentBanner tone="danger" icon={<FileWarning className="size-4" aria-hidden />} actions={retry}>
          Rootline settings on this PC (config.json) have a problem: {configErrors.map((e) => `${e.message}${e.fix ? ` ${e.fix}` : ''}`).join(' ')} Tools won’t start until it is fixed.
        </PersistentBanner>
      )}
      {rootUnavailable && (
        <PersistentBanner
          tone="danger"
          icon={<HardDrive className="size-4" aria-hidden />}
          actions={
            <Button size="sm" disabled={busy} onClick={run(async () => {
              await agentClient.recheckDataRoot().catch(() => undefined)
              await initStore()
            })}>
              <RefreshCw className={cn('size-3.5', busy && 'animate-spin')} aria-hidden />
              Recheck
            </Button>
          }
        >
          The data folder {root?.path ?? ''} can’t be used{root?.reason ? `: ${root.reason}` : ''}. {root?.fix ?? 'Plug in the drive or choose another data folder in Settings.'}
        </PersistentBanner>
      )}
      {s.mode === 'readonly' && !rootUnavailable && (
        <PersistentBanner
          tone="warning"
          icon={<Lock className="size-4" aria-hidden />}
          actions={
            <>
              {s.agent.kind === 'too_old' && AGENT_DOWNLOAD_URL && (
                <a href={AGENT_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer" className="font-medium underline">
                  Download the agent
                </a>
              )}
              {retry}
            </>
          }
        >
          Read-only: records are saved on this PC through the Rootline agent. {s.reason}
        </PersistentBanner>
      )}
    </>
  )
}
