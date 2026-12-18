import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { History, Loader2, Save } from 'lucide-react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Field } from '@/components/ui/form'
import { cloudClient, type Roles } from '@/services/cloudClient'
import { restoreFromBackup } from '@/services/storeSync'
import { useIsAdmin, useSync } from '@/features/agent/hooks'

const toList = (text: string) => text.split(/[\s,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean)

function RolesEditor({ roles, me }: { roles: Roles; me: string }) {
  const client = useQueryClient()
  const [admins, setAdmins] = useState(roles.admins.join('\n'))
  const [viewers, setViewers] = useState(roles.viewers.join('\n'))
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')

  const save = async () => {
    const next = { admins: toList(admins), viewers: toList(viewers) }
    const removeSelf = !next.admins.includes(me.toLowerCase())
    if (removeSelf && !window.confirm('You are removing your own admin role. Only another admin can give it back. Continue?')) return
    setBusy(true)
    setNote('')
    try {
      const saved = await cloudClient.setRoles({ ...next, removeSelf })
      setAdmins(saved.admins.join('\n'))
      setViewers(saved.viewers.join('\n'))
      setNote('Saved. Changes apply the next time each person loads the portal.')
      await client.invalidateQueries({ queryKey: ['cloud', 'roles'] })
    } catch (err) {
      const e = err as Error & { fix?: string }
      setNote(`${e.message} ${e.fix ?? ''}`.trim())
    } finally {
      setBusy(false)
    }
  }

  const area = 'h-24 w-full rounded-md border border-border bg-surface px-2 py-1 font-mono text-2xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring'
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Admins (one email per line)">
          {(id) => <textarea id={id} className={area} value={admins} onChange={(e) => setAdmins(e.target.value)} spellCheck={false} />}
        </Field>
        <Field label="Viewers: read only">
          {(id) => <textarea id={id} className={area} value={viewers} onChange={(e) => setViewers(e.target.value)} spellCheck={false} />}
        </Field>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="primary" disabled={busy} onClick={save}>
          {busy ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Save className="size-3.5" aria-hidden />}
          Save roles
        </Button>
        {note && <span className="text-2xs text-fg-muted">{note}</span>}
      </div>
    </>
  )
}

/** Shared records: who is admin or viewer. Everyone else who can sign in is a tester. */
export function PeoplePanel() {
  const s = useSync()
  const admin = useIsAdmin()
  const { data: roles, error } = useQuery({ queryKey: ['cloud', 'roles'], queryFn: () => cloudClient.roles(), enabled: admin })
  return (
    <Panel title="People and roles" info="Who can change the shared records. Who can sign in at all is set in Cloudflare Access.">
      <p className="mb-2 text-2xs text-fg-muted">
        You are <span className="font-medium text-fg">{s.who?.windowsUser ?? '—'}</span> ({s.who?.role ?? 'not signed in'}). Everyone who can sign in is a <b>tester</b> (runs tools, edits
        records) unless listed here. <b>Admins</b> also restore backups, replace or erase all records, and edit this list.
      </p>
      {!admin && <p className="text-2xs text-fg-muted">Only an admin can see and change the list.</p>}
      {admin && error && <p className="text-2xs text-danger-ink">{(error as Error).message}</p>}
      {admin && roles && <RolesEditor key={JSON.stringify(roles)} roles={roles} me={s.who?.windowsUser ?? ''} />}
    </Panel>
  )
}

/** Shared records: the last 3 saves and one backup a day for 14 days; an admin restores one. */
export function CloudBackupsPanel() {
  const admin = useIsAdmin()
  const client = useQueryClient()
  const { data: backups, refetch } = useQuery({ queryKey: ['cloud', 'backups'], queryFn: () => cloudClient.backups() })
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState('')
  const restore = async (b: string) => {
    if (!window.confirm(`Restore ${b}? The shared records go back to that save for everyone. What is there now becomes bak1, so this can be undone.`)) return
    setBusy(b)
    setNote('')
    try {
      await restoreFromBackup(b)
      await client.invalidateQueries()
      await refetch()
      setNote(`Restored ${b}.`)
    } catch (err) {
      const e = err as Error & { fix?: string }
      setNote(`${e.message} ${e.fix ?? ''}`.trim())
    } finally {
      setBusy('')
    }
  }
  return (
    <Panel title="Backups" info="Kept with the shared records: the last 3 saves (bak1 is the newest) and the first save of each day for 14 days">
      {!backups?.length && <p className="text-2xs text-fg-muted">No backups yet: they start with the first save.</p>}
      <ul className="max-h-56 space-y-1 overflow-auto">
        {backups?.map((b) => (
          <li key={b} className="flex items-center justify-between gap-2 rounded-sm border border-border px-2 py-1">
            <span className="font-mono text-2xs text-fg">{b}</span>
            <Button size="sm" disabled={!admin || busy !== ''} title={admin ? `Restore ${b}` : 'Needs the admin role'} onClick={() => void restore(b)}>
              {busy === b ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <History className="size-3.5" aria-hidden />}
              Restore
            </Button>
          </li>
        ))}
      </ul>
      {note && <p className="mt-2 text-2xs text-fg-muted">{note}</p>}
    </Panel>
  )
}
