import { useState } from 'react'
import { useNavigate } from 'react-router'
import { Pencil, Trash2 } from 'lucide-react'
import type { KnowledgeEntry } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Fact } from '@/components/ui/Fact'
import { Markdown } from '@/components/ui/Markdown'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { RecordHeader } from '@/components/records/RecordHeader'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { KNOWLEDGE_TYPE } from '@/components/ui/badges'
import { formatDate, relativeTime } from '@/lib/format'
import { useIsAdmin, useWritable } from '@/features/agent/hooks'
import { useDeleteKnowledge, useKnowledgeEntry } from './hooks'
import { KnowledgeFormDialog } from './KnowledgeFormDialog'

function KnowledgeBody({ k }: { k: KnowledgeEntry }) {
  const [editing, setEditing] = useState(false)
  const navigate = useNavigate()
  const isAdmin = useIsAdmin()
  const writable = useWritable()
  const remove = useDeleteKnowledge()
  const onDelete = () => {
    if (!window.confirm(`Delete ${k.key} “${k.title}”? Records linked to it lose the link. Its history stays in the activity log.`)) return
    remove.mutate(k.id, { onSuccess: () => navigate('/knowledge') })
  }
  return (
    <>
      <RecordHeader
        crumbs={[{ label: 'Knowledge Base', to: '/knowledge' }]}
        recordKey={k.key}
        title={k.title}
        badges={
          <>
            <SpecBadge spec={KNOWLEDGE_TYPE[k.type]} />
            {k.tags.map((t) => (
              <Badge key={t}>#{t}</Badge>
            ))}
          </>
        }
        actions={
          <>
            <Button size="sm" onClick={() => setEditing(true)} disabled={!writable}>
              <Pencil className="size-3.5" aria-hidden />
              Edit
            </Button>
            {isAdmin && (
              <Button size="sm" variant="ghost" onClick={onDelete} disabled={!writable || remove.isPending} title="Delete (admin)" className="hover:text-danger-ink">
                <Trash2 className="size-3.5" aria-hidden />
                Delete
              </Button>
            )}
          </>
        }
      />
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <section className="rounded-md border border-accent bg-accent-soft/40 p-3 text-sm text-fg">{k.summary}</section>
          <Panel>{k.body ? <Markdown source={k.body} /> : <p className="text-xs text-fg-subtle">No details written.</p>}</Panel>
        </div>
        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3">
              <Fact label="Products">{k.products.join(', ') || '—'}</Fact>
              <Fact label="Firmware" mono>
                {k.firmwareVersions.join(', ') || '—'}
              </Fact>
              <Fact label="Author">{k.author}</Fact>
              <Fact label="Updated">
                <span title={formatDate(k.updatedAt)}>{relativeTime(k.updatedAt)}</span>
              </Fact>
            </dl>
          </Panel>
          <LinkedRecords refs={k.links} owner={{ type: 'knowledge', id: k.id }} />
          <ActivityTimeline entity={{ type: 'knowledge', id: k.id }} />
        </aside>
      </div>
      {editing && <KnowledgeFormDialog entry={k} onClose={() => setEditing(false)} />}
    </>
  )
}

export function KnowledgeDetail({ id }: { id: string }) {
  const { data, isPending, isError } = useKnowledgeEntry(id)
  if (isPending) return <DetailSkeleton label="Loading entry" />
  if (isError) return <RecordNotFound what="Knowledge entry" id={id} backTo="/knowledge" backLabel="Back to Knowledge Base" />
  return <KnowledgeBody k={data} />
}
