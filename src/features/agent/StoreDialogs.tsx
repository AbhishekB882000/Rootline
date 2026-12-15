import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/Button'
import { agentClient } from '@/services/agentClient'
import { ASK_ADMIN, CLOUD, initStore, migrateCopy, migrateDismiss, migrateMerge, migrateSkip, restoreFromBackup } from '@/services/storeSync'
import { useIsAdmin, useIsPcAdmin, useSync } from './hooks'

/** "this PC's Rootline data folder" or "the shared Rootline records". */
const TARGET = CLOUD ? 'the shared Rootline records' : "this PC's Rootline data folder"
const noClose = () => {}

function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const run = (fn: () => Promise<unknown> | void) => async () => {
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (err) {
      const e = err as Error & { fix?: string }
      setError(`${e.message} ${e.fix ?? ''}`.trim())
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, run }
}

function ErrorLine({ text }: { text: string }) {
  return text ? (
    <p role="alert" className="mt-2 text-2xs text-danger-ink">
      {text}
    </p>
  ) : null
}

/** First run on a PC: no data folder yet. Nothing can be recorded until it is set. */
function DataRootGate() {
  const admin = useIsPcAdmin()
  const { busy, error, run } = useAction()
  const client = useQueryClient()
  const choose = run(async () => {
    const r = await agentClient.pickDataRoot()
    if (r) {
      await initStore()
      await client.invalidateQueries()
    }
  })
  return (
    <Modal
      title="Set the data folder before running any test."
      description="Every tool saves its test data, and the portal saves its records, in this folder on this PC. Pick a folder outside the Rootline folder, e.g. D:\RootlineData."
      onClose={noClose}
      footer={
        admin ? (
          <Button size="sm" variant="primary" disabled={busy} onClick={choose}>
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            Choose folder…
          </Button>
        ) : undefined
      }
    >
      {!admin && <p className="text-xs text-fg">Ask a Rootline admin on this PC to set the data folder.</p>}
      {admin && <p className="text-xs text-fg-muted">The folder dialog opens on this PC. It may appear behind the browser.</p>}
      <ErrorLine text={error} />
    </Modal>
  )
}

function CopyDialog({ count }: { count: number }) {
  const { busy, error, run } = useAction()
  return (
    <Modal
      title="Records found in this browser"
      onClose={noClose}
      footer={
        <>
          <Button size="sm" disabled={busy} onClick={run(migrateSkip)}>
            Skip
          </Button>
          <Button size="sm" variant="primary" disabled={busy} onClick={run(migrateCopy)}>
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            Copy
          </Button>
        </>
      }
    >
      <p className="text-xs text-fg">Found {count} records saved in this browser. Copy them to {TARGET}?</p>
      <p className="mt-1 text-2xs text-fg-muted">Skip starts with no records. The browser copy is kept aside either way, never deleted.</p>
      <ErrorLine text={error} />
    </Modal>
  )
}

function MergeDialog({ count }: { count: number }) {
  const { busy, error, run } = useAction()
  const [done, setDone] = useState<number | null>(null)
  if (done !== null) return null
  return (
    <Modal
      title="Merge this browser's records?"
      onClose={noClose}
      footer={
        <>
          <Button size="sm" disabled={busy} onClick={run(migrateDismiss)}>
            Keep separate
          </Button>
          <Button size="sm" variant="primary" disabled={busy} onClick={run(async () => setDone(await migrateMerge()))}>
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            Merge
          </Button>
        </>
      }
    >
      <p className="text-xs text-fg">
        {CLOUD ? 'There are shared records already' : 'This PC already has records'}, and this browser also kept {count} records from before. Merge them? Records are matched by id; when both have the same record, the newer one is kept. Each merged record is noted in its activity.
      </p>
      <ErrorLine text={error} />
    </Modal>
  )
}

function CorruptDialog({ backups, reason }: { backups: string[]; reason: string }) {
  const admin = useIsAdmin()
  const { busy, error, run } = useAction()
  return (
    <Modal title={CLOUD ? 'The shared records are damaged' : 'The records file on this PC is damaged'} description={reason} onClose={noClose}>
      <p className="text-xs text-fg">Nothing was loaded or changed. Restore the records from a backup:</p>
      {!backups.length && <p className="mt-2 text-xs text-fg-muted">{CLOUD ? 'No backups were found.' : "No backups were found in the data folder's portal folder."}</p>}
      <ul className="mt-2 space-y-1">
        {backups.map((b) => (
          <li key={b} className="flex items-center justify-between gap-2 rounded-sm border border-border px-2 py-1">
            <span className="font-mono text-2xs text-fg">{b}</span>
            <Button size="sm" disabled={!admin || busy} title={admin ? `Restore ${b}` : ASK_ADMIN} onClick={run(() => restoreFromBackup(b))}>
              Restore
            </Button>
          </li>
        ))}
      </ul>
      {!admin && <p className="mt-2 text-2xs text-fg-muted">Restoring needs the admin role. {ASK_ADMIN}</p>}
      <ErrorLine text={error} />
    </Modal>
  )
}

/** The dialogs the record store needs answered before anything else. */
export function StoreDialogs() {
  const s = useSync()
  if (s.mode === 'corrupt') return <CorruptDialog backups={s.backups} reason={s.reason} />
  // Shared records don't need a data folder: tools say so when they need one (Settings sets it).
  if (!CLOUD && s.agent.kind === 'connected' && !s.agent.dataRootSet) return <DataRootGate />
  if (s.mode === 'choose' && s.migration?.kind === 'copy') return <CopyDialog count={s.migration.count} />
  if (s.mode === 'disk' && s.migration?.kind === 'merge') return <MergeDialog count={s.migration.count} />
  return null
}
