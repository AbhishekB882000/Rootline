import { useState, type FormEvent } from 'react'
import { CheckSquare, FileText, Square } from 'lucide-react'
import type { FieldCase } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Fact } from '@/components/ui/Fact'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { TextInput } from '@/components/ui/form'
import { RecordHeader } from '@/components/records/RecordHeader'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { StatusChange } from '@/components/records/StatusChange'
import { EditableText } from '@/components/records/EditableText'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { FIELD_STATUS, SEVERITY } from '@/components/ui/badges'
import { CURRENT_USER, FIELD_STATUSES } from '@/services'
import { formatDate, formatDateTime, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useFieldCase, useFieldMutations } from './hooks'

function BulletList({ items, empty }: { items: string[]; empty: string }) {
  if (!items.length) return <p className="text-xs text-fg-subtle">{empty}</p>
  return (
    <ul className="list-disc space-y-0.5 pl-5 text-xs text-fg">
      {items.map((t) => (
        <li key={t}>{t}</li>
      ))}
    </ul>
  )
}

function Investigation({ c, onAdd, pending }: { c: FieldCase; onAdd: (text: string) => void; pending: boolean }) {
  const [text, setText] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    onAdd(text)
    setText('')
  }
  return (
    <Panel title="Investigation Steps" info="What was tried, in order. Saves the next person from repeating it.">
      <ol className="space-y-2">
        {c.investigationSteps.map((s, i) => (
          <li key={s.id} className="flex gap-2.5">
            <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-surface-3 text-2xs font-semibold text-fg-muted">{i + 1}</span>
            <div className="min-w-0">
              <p className="text-xs text-fg">{s.text}</p>
              <p className="text-2xs text-fg-subtle" title={formatDateTime(s.at)}>
                {relativeTime(s.at)} · {s.by}
              </p>
            </div>
          </li>
        ))}
        {c.investigationSteps.length === 0 && <li className="text-xs text-fg-subtle">No steps recorded yet.</li>}
      </ol>
      <form onSubmit={submit} className="mt-3 flex gap-2 border-t border-border pt-3">
        <TextInput value={text} onChange={(e) => setText(e.target.value)} placeholder="Add a step, e.g. Swapped CP cable; fault persists" aria-label="New investigation step" />
        <Button size="md" type="submit" disabled={!text.trim() || pending}>
          Add
        </Button>
      </form>
    </Panel>
  )
}

function PendingActions({ c, m }: { c: FieldCase; m: ReturnType<typeof useFieldMutations> }) {
  const [text, setText] = useState('')
  const [owner, setOwner] = useState(CURRENT_USER)
  const open = c.pendingActions.filter((a) => !a.done).length
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    m.addAction.mutate({ text, owner })
    setText('')
  }
  return (
    <Panel title="Pending Actions" actions={<span className="text-2xs text-fg-subtle">{open} open</span>}>
      <ul className="space-y-1">
        {c.pendingActions.map((a) => (
          <li key={a.id}>
            <button
              type="button"
              onClick={() => m.toggleAction.mutate(a.id)}
              disabled={m.toggleAction.isPending}
              className="flex w-full items-start gap-2 rounded-sm px-1 py-1 text-left hover:bg-surface-2"
            >
              {a.done ? <CheckSquare className="mt-px size-3.5 shrink-0 text-accent-strong" /> : <Square className="mt-px size-3.5 shrink-0 text-fg-subtle" />}
              <span className={cn('flex-1 text-xs', a.done ? 'text-fg-subtle line-through' : 'text-fg')}>{a.text}</span>
              <span className="shrink-0 text-2xs text-fg-subtle">{a.owner}</span>
            </button>
          </li>
        ))}
        {c.pendingActions.length === 0 && <li className="text-xs text-fg-subtle">No actions.</li>}
      </ul>
      <form onSubmit={submit} className="mt-3 flex flex-wrap gap-2 border-t border-border pt-3">
        <div className="min-w-40 flex-1">
          <TextInput value={text} onChange={(e) => setText(e.target.value)} placeholder="New action" aria-label="New action" />
        </div>
        <div className="w-40">
          <TextInput value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Owner" aria-label="Owner" />
        </div>
        <Button size="md" type="submit" disabled={!text.trim() || m.addAction.isPending}>
          Add
        </Button>
      </form>
    </Panel>
  )
}

function FieldBody({ c }: { c: FieldCase }) {
  const m = useFieldMutations(c.id)
  return (
    <>
      <RecordHeader
        crumbs={[{ label: 'Field Issues', to: '/field' }]}
        recordKey={c.key}
        title={c.title}
        badges={
          <>
            <SpecBadge spec={FIELD_STATUS[c.status]} />
            <SpecBadge spec={SEVERITY[c.severity]} />
            <span className="text-2xs text-fg-muted">
              {c.site}, {c.location} · reported {formatDate(c.reportedAt)}
            </span>
          </>
        }
        actions={
          <StatusChange
            recordKey={c.key}
            current={c.status}
            statuses={FIELD_STATUSES}
            specs={FIELD_STATUS}
            pending={m.setStatus.isPending}
            onChange={(to, note) => m.setStatus.mutateAsync({ to, note })}
          />
        }
      />

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Site & Charger">
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Fact label="Site">{c.site}</Fact>
              <Fact label="Location">{c.location}</Fact>
              <Fact label="Customer">{c.customer}</Fact>
              <Fact label="Serial" mono>
                {c.chargerSerial}
              </Fact>
              <Fact label="Model">{c.chargerModel}</Fact>
              <Fact label="HW revision">{c.hwRevision}</Fact>
              <Fact label="Firmware" mono>
                {c.firmwareVersion}
              </Fact>
              <Fact label="Product">{c.product}</Fact>
            </dl>
            <h3 className="mb-1 mt-3 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">Field conditions</h3>
            <div className="flex flex-wrap gap-1.5">
              {c.fieldConditions.map((f) => (
                <Badge key={f} tone="info">
                  {f}
                </Badge>
              ))}
              {c.fieldConditions.length === 0 && <span className="text-xs text-fg-subtle">Not recorded.</span>}
            </div>
          </Panel>

          <div className="grid gap-3 lg:grid-cols-2">
            <Panel title="Observations">
              <BulletList items={c.observations} empty="No observations yet." />
            </Panel>
            <Panel title="Logs Collected" actions={<span className="text-2xs text-fg-subtle">{c.logsCollected.length}</span>}>
              {c.logsCollected.length === 0 ? (
                <p className="text-xs text-fg-subtle">No logs collected yet.</p>
              ) : (
                <ul className="space-y-1">
                  {c.logsCollected.map((l) => (
                    <li key={l} className="flex items-center gap-1.5 font-mono text-2xs text-fg">
                      <FileText className="size-3.5 shrink-0 text-fg-muted" aria-hidden />
                      {l}
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>

          <Investigation c={c} pending={m.addStep.isPending} onAdd={(text) => m.addStep.mutate(text)} />

          <div className="grid gap-3 lg:grid-cols-2">
            <EditableText title="Suspected Cause" value={c.suspectedCause} placeholder="Not identified yet." onSave={(suspectedCause) => m.update.mutateAsync({ suspectedCause })} />
            <EditableText title="Resolution" value={c.resolution} placeholder="Not resolved yet." onSave={(resolution) => m.update.mutateAsync({ resolution })} />
          </div>

          <PendingActions c={c} m={m} />
        </div>

        <aside className="space-y-3">
          <LinkedRecords refs={c.links} owner={{ type: 'field_case', id: c.id }} />
          <ActivityTimeline entity={{ type: 'field_case', id: c.id }} />
        </aside>
      </div>
    </>
  )
}

export function FieldDetail({ id }: { id: string }) {
  const { data, isPending, isError } = useFieldCase(id)
  if (isPending) return <DetailSkeleton label="Loading field case" />
  if (isError) return <RecordNotFound what="Field case" id={id} backTo="/field" backLabel="Back to Field Issues" />
  return <FieldBody c={data} />
}
