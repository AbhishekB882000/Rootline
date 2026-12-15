import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FolderOpen, Link2, Loader2, RefreshCw, Unlink } from 'lucide-react'
import { APP_VERSION } from '@/config'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Fact } from '@/components/ui/Fact'
import { Badge } from '@/components/ui/Badge'
import { downloadBackup } from '@/lib/backup'
import { agentClient } from '@/services/agentClient'
import { CLOUD, initStore } from '@/services/storeSync'
import { chipFor } from '@/features/agent/agentState'
import { PairDialog } from '@/features/agent/PairDialog'
import { useIsPcAdmin, useSync } from '@/features/agent/hooks'
import { CloudBackupsPanel, PeoplePanel } from './CloudPanels'

const MODE_TEXT = {
  loading: 'Loading…',
  disk: CLOUD ? 'Shared online: everyone signed in sees the same records' : 'Saved on this PC (data folder) through the Rootline agent',
  readonly: 'Read-only',
  choose: 'Waiting for your choice (records found in this browser)',
  corrupt: 'Damaged records file: restore needed',
} as const

/** This PC: the agent connection, who you are, the data folder, the records (and, shared: people and backups). */
export default function SettingsPage() {
  const s = useSync()
  const admin = useIsPcAdmin()
  const client = useQueryClient()
  const connected = s.agent.kind === 'connected'
  const { data: root, refetch } = useQuery({ queryKey: ['agent', 'data-root'], queryFn: () => agentClient.dataRoot(), enabled: connected })
  const [pairing, setPairing] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const chip = chipFor(s.agent)

  const act = (name: string, fn: () => Promise<unknown>) => async () => {
    setBusy(name)
    setError('')
    try {
      await fn()
      await refetch()
      await client.invalidateQueries()
    } catch (err) {
      const e = err as Error & { fix?: string }
      setError(`${e.message} ${e.fix ?? ''}`.trim())
    } finally {
      setBusy('')
    }
  }

  const change = act('change', async () => {
    if (await agentClient.pickDataRoot()) await initStore()
  })
  const recheck = act('recheck', async () => {
    await agentClient.recheckDataRoot()
    await initStore()
  })
  const unpair = act('unpair', async () => {
    await agentClient.unpair()
    await initStore()
  })

  return (
    <>
      <PageHeader title="Settings" meta={CLOUD ? 'The shared records, and this PC’s Rootline agent and data folder' : "This PC's Rootline agent, the data folder and your records"} />
      {error && (
        <p role="alert" className="mb-3 rounded-md border border-danger bg-danger-soft px-3 py-2 text-xs text-danger-ink">
          {error}
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="This PC" info={CLOUD ? 'The Rootline agent launches tools on this PC and saves their test data in the data folder' : 'The Rootline agent launches tools and keeps your records on this PC'}>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Badge tone={chip.tone}>{chip.label}</Badge>
            <span className="ml-auto flex gap-2">
              {(s.agent.kind === 'not_paired' || s.agent.kind === 'unchecked') && (
                <Button size="sm" variant="primary" onClick={() => setPairing(true)}>
                  <Link2 className="size-3.5" aria-hidden />
                  Connect this PC
                </Button>
              )}
              {connected && (
                <Button size="sm" disabled={busy !== ''} onClick={unpair} title="This browser stops using the agent on this PC">
                  <Unlink className="size-3.5" aria-hidden />
                  Unpair
                </Button>
              )}
              {!connected && s.agent.kind !== 'unchecked' && (
                <Button size="sm" disabled={busy !== ''} onClick={act('retry', initStore)}>
                  <RefreshCw className="size-3.5" aria-hidden />
                  Retry
                </Button>
              )}
            </span>
          </div>
          <dl className="grid grid-cols-2 gap-3">
            <Fact label="Portal version">v{APP_VERSION}</Fact>
            <Fact label="Agent version">{'version' in s.agent ? `v${s.agent.version}` : s.agent.kind === 'too_old' ? `v${s.agent.have}` : '—'}</Fact>
            <Fact label="Windows user">{s.pc?.windowsUser ?? '—'}</Fact>
            <Fact label="Role on this PC">{s.pc?.role ?? '—'}</Fact>
          </dl>
        </Panel>

        <Panel title="Data folder" info={CLOUD ? 'Test data from the tools is saved here, on this PC' : "All test data and the portal's records are saved here"}>
          <dl className="grid gap-3">
            <Fact label="Folder">
              <span className="break-all font-mono text-2xs">{root?.path ?? (connected ? 'Not set' : '—')}</span>
            </Fact>
            <Fact label="Status">{root ? (root.ok ? 'OK' : root.set ? `Can’t be used: ${root.reason}` : 'Not set') : '—'}</Fact>
          </dl>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" variant="primary" disabled={!connected || !admin || busy !== ''} title={admin ? 'Opens the folder dialog on this PC' : 'Needs the admin role on this PC'} onClick={change}>
              {busy === 'change' ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <FolderOpen className="size-3.5" aria-hidden />}
              Change…
            </Button>
            <Button size="sm" disabled={!connected || !root?.set || busy !== ''} onClick={recheck}>
              <RefreshCw className="size-3.5" aria-hidden />
              Recheck
            </Button>
          </div>
          {!admin && connected && <p className="mt-2 text-2xs text-fg-muted">Only a Rootline admin on this PC can change the data folder.</p>}
        </Panel>

        <Panel title="Records">
          <dl className="grid grid-cols-2 gap-3">
            <Fact label="Where">{MODE_TEXT[s.mode]}</Fact>
            <Fact label="Saving">{s.saveError ? 'NOT SAVED' : s.saving ? 'Saving…' : 'Up to date'}</Fact>
          </dl>
          <div className="mt-3">
            <Button size="sm" onClick={() => void downloadBackup()}>
              <Download className="size-3.5" aria-hidden />
              Export backup (JSON)
            </Button>
          </div>
          <p className="mt-2 text-2xs text-fg-muted">
            {CLOUD ? 'The last 3 saves and one backup a day for 14 days are kept with the shared records (Backups).' : 'The agent also keeps the last 3 saves and one backup a day for 14 days in the data folder (portal folder).'}
          </p>
        </Panel>
        {CLOUD && <CloudBackupsPanel />}
        {CLOUD && <PeoplePanel />}
      </div>
      {pairing && <PairDialog onClose={() => setPairing(false)} />}
    </>
  )
}
