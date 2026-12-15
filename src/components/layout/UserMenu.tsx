import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, CloudUpload, Download, HardDrive, Link2, Pencil, Settings, Trash2, Unlink, Upload } from 'lucide-react'
import { APP_VERSION } from '@/config'
import { CURRENT_USER, dataService } from '@/services'
import { agentClient } from '@/services/agentClient'
import { CLOUD, copyFromPc, initStore } from '@/services/storeSync'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextInput } from '@/components/ui/form'
import { downloadBackup } from '@/lib/backup'
import { useIsAdmin, useSync, useWritable } from '@/features/agent/hooks'
import { PairDialog } from '@/features/agent/PairDialog'

const initials = (name: string) =>
  (name.trim().split(/\s+/).length > 1 ? name.trim().split(/\s+/).map((w) => w[0]).join('') : name.trim().replace(/^.*\\/, '')).slice(0, 2).toUpperCase()

/** Where "all records" are, for confirmations. */
const ALL_RECORDS = CLOUD ? 'ALL shared records (everyone’s)' : 'ALL records on this PC'

/** User button: who you are, the agent connection on this PC, and the records menu. */
export function UserMenu() {
  const navigate = useNavigate()
  const client = useQueryClient()
  const sync = useSync()
  const admin = useIsAdmin()
  const writable = useWritable()
  const [open, setOpen] = useState(false)
  const [erasing, setErasing] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [pairing, setPairing] = useState(false)
  const [importing, setImporting] = useState<{ name: string; text: string } | null>(null)
  const [name, setName] = useState(() => dataService.displayName())
  const [newName, setNewName] = useState(name)
  const [message, setMessage] = useState('')
  const ref = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const { data: stats } = useQuery({ queryKey: ['data-stats'], queryFn: () => dataService.stats(), enabled: open })

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false)
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const refreshAll = () => {
    client.removeQueries()
    navigate('/')
  }

  const pickImport = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setImporting({ name: file.name, text: await file.text() })
    setOpen(false)
  }

  const runImport = async (mode: 'merge' | 'replace') => {
    if (!importing) return
    if (mode === 'replace' && !window.confirm(`Replace ${ALL_RECORDS} with "${importing.name}"? Export a backup first if you need the current records.`)) return
    try {
      const s = await dataService.importJson(importing.text, mode)
      setMessage(`${mode === 'merge' ? 'Merged' : 'Imported'} ${importing.name}: ${s.records} records now.`)
      setImporting(null)
      refreshAll()
    } catch (err) {
      setMessage((err as Error).message)
      setImporting(null)
    }
  }

  const erase = async () => {
    try {
      await dataService.eraseAll()
    } catch (err) {
      setMessage((err as Error).message)
    }
    setErasing(false)
    setConfirmText('')
    setOpen(false)
    refreshAll()
  }

  const rename = async () => {
    await dataService.setUserName(newName.trim())
    setName(newName.trim())
    setRenaming(false)
  }

  const copyPc = async () => {
    setOpen(false)
    const host = sync.agent.kind === 'connected' ? sync.agent.host : 'this PC'
    if (!window.confirm(`Copy the records kept on ${host} into the shared records? They are merged: matched by id, the newer one is kept, nothing is deleted.`)) return
    try {
      const n = await copyFromPc()
      setMessage(n ? `Copied ${n} records from ${host}.` : `Nothing new to copy from ${host}.`)
      refreshAll()
    } catch (err) {
      setMessage((err as Error).message)
    }
  }

  const unpair = async () => {
    setOpen(false)
    try {
      await agentClient.unpair()
    } finally {
      await initStore()
    }
  }

  const item = 'flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-xs text-fg hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-50'
  const where =
    sync.mode === 'disk'
      ? CLOUD
        ? 'Records are shared online'
        : 'Records are saved on this PC (data folder) through the Rootline agent'
      : sync.mode === 'readonly'
        ? CLOUD
          ? 'Read-only: the shared records can’t be reached or you are not signed in'
          : 'Read-only: the Rootline agent or the data folder is not available'
        : 'Records are not loaded yet'
  const canCopyPc = CLOUD && writable && sync.agent.kind === 'connected' && sync.agent.dataRootSet && sync.agent.dataRootOk

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-haspopup="menu"
        className="flex items-center gap-1.5 rounded-md py-1 pl-1 pr-1.5 hover:bg-topbar-hover"
      >
        <span className="flex size-6 items-center justify-center rounded-full bg-white text-2xs font-bold text-topbar">{initials(name)}</span>
        <span className="hidden text-xs font-medium sm:inline">{name}</span>
        <ChevronDown className="size-3.5 text-topbar-muted" aria-hidden />
      </button>

      {open && (
        <div role="menu" className="absolute right-0 top-full z-40 mt-1 w-72 rounded-md border border-border bg-surface p-1.5 text-fg shadow-pop">
          <div className="flex items-start gap-2 border-b border-border px-2 pb-2 pt-1">
            <HardDrive className="mt-0.5 size-4 shrink-0 text-fg-muted" aria-hidden />
            <p className="text-2xs text-fg-muted">
              {where}
              {stats && ` (${stats.records} records, ${stats.sizeKb} KB)`}.
              <br />
              Signed in {CLOUD ? '' : 'on this PC '}as <span className="font-medium text-fg">{CURRENT_USER}</span>
              {sync.who && ` (${sync.who.role})`}.
              {CLOUD && sync.pc && (
                <>
                  <br />
                  This PC: {sync.pc.windowsUser} ({sync.pc.role}).
                </>
              )}
            </p>
          </div>
          <Link to="/settings" role="menuitem" className={item} onClick={() => setOpen(false)}>
            <Settings className="size-3.5 text-fg-muted" aria-hidden />
            Settings
          </Link>
          {(sync.agent.kind === 'not_paired' || sync.agent.kind === 'unchecked') && (
            <button type="button" role="menuitem" className={item} onClick={() => { setPairing(true); setOpen(false) }}>
              <Link2 className="size-3.5 text-fg-muted" aria-hidden />
              This PC: Connect
            </button>
          )}
          {sync.agent.kind === 'connected' && (
            <button type="button" role="menuitem" className={item} onClick={unpair}>
              <Unlink className="size-3.5 text-fg-muted" aria-hidden />
              This PC: Unpair
            </button>
          )}
          {canCopyPc && (
            <button type="button" role="menuitem" className={item} onClick={copyPc} title="Merge the records this PC kept in its data folder into the shared records">
              <CloudUpload className="size-3.5 text-fg-muted" aria-hidden />
              Copy records from this PC…
            </button>
          )}
          <button type="button" role="menuitem" className={item} onClick={() => { setRenaming(true); setOpen(false) }}>
            <Pencil className="size-3.5 text-fg-muted" aria-hidden />
            Change display name…
          </button>
          <button type="button" role="menuitem" className={item} onClick={() => { void downloadBackup(); setOpen(false) }}>
            <Download className="size-3.5 text-fg-muted" aria-hidden />
            Export backup (JSON)
          </button>
          <button type="button" role="menuitem" className={item} disabled={!writable} onClick={() => fileRef.current?.click()}>
            <Upload className="size-3.5 text-fg-muted" aria-hidden />
            Import backup…
          </button>
          {admin && (
            <button type="button" role="menuitem" className={`${item} text-danger-ink`} disabled={!writable} onClick={() => setErasing(true)}>
              <Trash2 className="size-3.5" aria-hidden />
              Erase all data…
            </button>
          )}
          {message && <p className="px-2 pt-1 text-2xs text-fg-muted">{message}</p>}
          <p className="border-t border-border px-2 pt-1.5 text-2xs text-fg-subtle">
            Rootline v{APP_VERSION}
            {sync.agent.kind === 'connected' && ` · agent v${sync.agent.version}`}
          </p>
          <input ref={fileRef} type="file" accept="application/json,.json" className="hidden" onChange={pickImport} />
        </div>
      )}

      {pairing && <PairDialog onClose={() => setPairing(false)} />}

      {importing && (
        <Modal
          title={`Import ${importing.name}`}
          description={`Merge adds the file's records to ${CLOUD ? 'the shared records' : 'the records on this PC'}: records are matched by id and the newer one is kept. Nothing is deleted.`}
          onClose={() => setImporting(null)}
          footer={
            <>
              <Button size="sm" onClick={() => setImporting(null)}>
                Cancel
              </Button>
              {admin && (
                <Button size="sm" className="text-danger-ink" onClick={() => void runImport('replace')} title={`Admin only: deletes ${ALL_RECORDS} first`}>
                  Replace all…
                </Button>
              )}
              <Button size="sm" variant="primary" onClick={() => void runImport('merge')}>
                Merge
              </Button>
            </>
          }
        >
          <p className="text-xs text-fg-muted">{admin ? `Replace all (admin) deletes ${ALL_RECORDS} and loads the file instead.` : 'Only a Rootline admin can replace all records.'}</p>
        </Modal>
      )}

      {renaming && (
        <Modal
          title="Change display name"
          description={`Shown in this menu. Records always name your ${CLOUD ? 'sign-in' : 'Windows user'} (${CURRENT_USER}).`}
          onClose={() => setRenaming(false)}
          footer={
            <>
              <Button size="sm" onClick={() => setRenaming(false)}>
                Cancel
              </Button>
              <Button size="sm" variant="primary" disabled={!newName.trim()} onClick={rename}>
                Save
              </Button>
            </>
          }
        >
          <Field label="Display name">
            {(id) => <TextInput id={id} autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} />}
          </Field>
        </Modal>
      )}

      {erasing && (
        <Modal
          title="Erase all data"
          description={CLOUD
            ? 'Deletes every task, issue, plan, case, knowledge entry, tool and activity in the shared records, for everyone. The last saves are kept as backups, but treat this as final.'
            : 'Deletes every task, issue, plan, case, knowledge entry, tool and activity on this PC. The agent keeps the last saves in the data folder, but treat this as final.'}
          onClose={() => setErasing(false)}
          footer={
            <>
              <Button size="sm" onClick={() => setErasing(false)}>
                Cancel
              </Button>
              <Button size="sm" variant="primary" className="bg-danger hover:bg-danger" disabled={confirmText !== 'ERASE'} onClick={erase}>
                Erase everything
              </Button>
            </>
          }
        >
          <Field label='Type "ERASE" to confirm'>
            {(id) => <TextInput id={id} autoFocus value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />}
          </Field>
        </Modal>
      )}
    </div>
  )
}
