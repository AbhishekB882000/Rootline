import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { useNavigate } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Download, HardDrive, Pencil, Trash2, Upload } from 'lucide-react'
import { CURRENT_USER, dataService } from '@/services'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextInput } from '@/components/ui/form'

const initials = (name: string) =>
  (name.trim().split(/\s+/).length > 1 ? name.trim().split(/\s+/).map((w) => w[0]).join('') : name.trim()).slice(0, 2).toUpperCase()

/** User button. Holds the data menu: all records live in this browser until there is a backend. */
export function UserMenu() {
  const navigate = useNavigate()
  const client = useQueryClient()
  const [open, setOpen] = useState(false)
  const [erasing, setErasing] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [newName, setNewName] = useState(CURRENT_USER)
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

  const exportBackup = async () => {
    const json = await dataService.exportJson()
    const url = URL.createObjectURL(new Blob([json], { type: 'application/json' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `rootline-backup-${new Date().toISOString().slice(0, 10)}.json`
    a.click()
    URL.revokeObjectURL(url)
    setOpen(false)
  }

  const importBackup = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    if (!window.confirm(`Replace ALL current data with "${file.name}"? Export a backup first if you need the current data.`)) return
    try {
      const s = await dataService.importJson(await file.text())
      setMessage(`Imported ${s.records} records.`)
      refreshAll()
    } catch (err) {
      setMessage((err as Error).message)
    }
  }

  const erase = async () => {
    await dataService.eraseAll()
    setErasing(false)
    setConfirmText('')
    setOpen(false)
    refreshAll()
  }

  const rename = async () => {
    await dataService.setUserName(newName.trim())
    window.location.reload()
  }

  const item = 'flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-xs text-fg hover:bg-surface-2'

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-haspopup="menu"
        className="flex items-center gap-1.5 rounded-md py-1 pl-1 pr-1.5 hover:bg-topbar-hover"
      >
        <span className="flex size-6 items-center justify-center rounded-full bg-white text-2xs font-bold text-topbar">{initials(CURRENT_USER)}</span>
        <span className="hidden text-xs font-medium sm:inline">{CURRENT_USER}</span>
        <ChevronDown className="size-3.5 text-topbar-muted" aria-hidden />
      </button>

      {open && (
        <div role="menu" className="absolute right-0 top-full z-40 mt-1 w-64 rounded-md border border-border bg-surface p-1.5 text-fg shadow-pop">
          <div className="flex items-start gap-2 border-b border-border px-2 pb-2 pt-1">
            <HardDrive className="mt-0.5 size-4 shrink-0 text-fg-muted" aria-hidden />
            <p className="text-2xs text-fg-muted">
              Data is saved in this browser only
              {stats && ` (${stats.records} records, ${stats.sizeKb} KB)`}. Export a backup regularly.
            </p>
          </div>
          <button
            type="button"
            role="menuitem"
            className={item}
            onClick={() => {
              setRenaming(true)
              setOpen(false)
            }}
          >
            <Pencil className="size-3.5 text-fg-muted" aria-hidden />
            Change your name…
          </button>
          <button type="button" role="menuitem" className={item} onClick={exportBackup}>
            <Download className="size-3.5 text-fg-muted" aria-hidden />
            Export backup (JSON)
          </button>
          <button type="button" role="menuitem" className={item} onClick={() => fileRef.current?.click()}>
            <Upload className="size-3.5 text-fg-muted" aria-hidden />
            Import backup…
          </button>
          <button type="button" role="menuitem" className={`${item} text-danger-ink`} onClick={() => setErasing(true)}>
            <Trash2 className="size-3.5" aria-hidden />
            Erase all data…
          </button>
          {message && <p className="px-2 pt-1 text-2xs text-fg-muted">{message}</p>}
          <input ref={fileRef} type="file" accept="application/json,.json" className="hidden" onChange={importBackup} />
        </div>
      )}

      {renaming && (
        <Modal
          title="Change your name"
          description="Shown on the records you create from now on. Existing records keep the name they were made with."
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
          <Field label="Your name">
            {(id) => <TextInput id={id} autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} />}
          </Field>
        </Modal>
      )}

      {erasing && (
        <Modal
          title="Erase all data"
          description="Deletes every task, issue, plan, case, knowledge entry, tool and activity from this browser. This cannot be undone."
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
