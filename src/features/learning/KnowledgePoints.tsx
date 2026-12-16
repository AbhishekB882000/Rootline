import { useState } from 'react'
import { Link } from 'react-router'
import { BookOpen, History, Pencil, Plus, Trash2 } from 'lucide-react'
import type { KnowledgeEntry } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { KNOWLEDGE_TYPE } from '@/components/ui/badges'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { formatDateTime, relativeTime } from '@/lib/format'
import { useIsAdmin, useWritable } from '@/features/agent/hooks'
import { KnowledgeFormDialog } from '@/features/knowledge/KnowledgeFormDialog'
import { useDeleteKnowledge, useKnowledgeHistory } from '@/features/knowledge/hooks'

const NOT_WRITABLE = 'Records can’t be changed right now (see the banner at the top).'

/**
 * Lessons and RCAs everyone adds and edits from here. Each shows who added it and who edited it
 * last, with its full history one click away. Only an admin can delete one.
 */
export function KnowledgePoints({ entries }: { entries: KnowledgeEntry[] }) {
  const writable = useWritable()
  const isAdmin = useIsAdmin()
  const { data: history = {} } = useKnowledgeHistory(entries.map((k) => k.id))
  const remove = useDeleteKnowledge()
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<KnowledgeEntry | null>(null)
  const [open, setOpen] = useState<string | null>(null)

  const onDelete = (k: KnowledgeEntry) => {
    if (window.confirm(`Delete ${k.key} “${k.title}”? Records linked to it lose the link. Its history stays in the activity log.`)) remove.mutate(k.id)
  }

  return (
    <Panel
      title="Knowledge Points"
      info="Lessons and RCAs. Anyone can add one or edit it; every change is kept with who made it. Only an admin can delete."
      actions={
        <span className="flex items-center gap-3">
          <Link to="/knowledge?type=lesson" className="text-2xs font-medium text-accent-strong hover:underline">
            All lessons
          </Link>
          <Button size="sm" variant="primary" disabled={!writable} title={writable ? undefined : NOT_WRITABLE} onClick={() => setAdding(true)}>
            <Plus className="size-3.5" aria-hidden />
            Add knowledge point
          </Button>
        </span>
      }
    >
      {entries.length === 0 ? (
        <EmptyState message="No knowledge points yet. Add what you learned so the next person starts from it." icon={BookOpen} />
      ) : (
        <ul className="divide-y divide-border">
          {entries.map((k) => {
            const h = history[k.id]
            const shown = open === k.id
            return (
              <li key={k.id} className="py-2">
                <div className="flex items-start gap-2">
                  <Link to={`/knowledge/${k.id}`} className="w-14 shrink-0 pt-0.5 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                    {k.key}
                  </Link>
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-2 text-xs">
                      <SpecBadge spec={KNOWLEDGE_TYPE[k.type]} />
                      <Link to={`/knowledge/${k.id}`} className="min-w-0 truncate font-medium text-fg hover:text-accent-strong">
                        {k.title}
                      </Link>
                    </p>
                    {k.summary && <p className="mt-0.5 line-clamp-2 text-2xs text-fg-muted">{k.summary}</p>}
                    <p className="mt-0.5 text-2xs text-fg-subtle">
                      Added by <span className="text-fg-muted">{h?.addedBy ?? k.author}</span>{' '}
                      <span title={formatDateTime(h?.addedAt ?? k.createdAt)}>{relativeTime(h?.addedAt ?? k.createdAt)}</span>
                      {h?.editedBy && h.editedAt && (
                        <>
                          {' · '}edited by <span className="text-fg-muted">{h.editedBy}</span> <span title={formatDateTime(h.editedAt)}>{relativeTime(h.editedAt)}</span>
                          {h.edits > 1 && ` (${h.edits} edits)`}
                        </>
                      )}
                    </p>
                  </div>
                  <span className="flex shrink-0 items-center gap-0.5">
                    <Button size="sm" variant="ghost" disabled={!writable} onClick={() => setEditing(k)} title={writable ? `Edit ${k.key}` : NOT_WRITABLE} aria-label={`Edit ${k.key}`}>
                      <Pencil className="size-3.5" aria-hidden />
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setOpen(shown ? null : k.id)} title="History: who added and edited it" aria-label={`History of ${k.key}`} aria-expanded={shown}>
                      <History className="size-3.5" aria-hidden />
                    </Button>
                    {isAdmin && (
                      <Button size="sm" variant="ghost" disabled={!writable || remove.isPending} onClick={() => onDelete(k)} title={`Delete ${k.key} (admin)`} aria-label={`Delete ${k.key}`} className="hover:text-danger-ink">
                        <Trash2 className="size-3.5" aria-hidden />
                      </Button>
                    )}
                  </span>
                </div>
                {shown && (
                  <div className="ml-16 mt-2 rounded-md border border-border bg-surface-2 p-2">
                    <ActivityTimeline entity={{ type: 'knowledge', id: k.id }} bare />
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {remove.isError && <p className="mt-2 text-2xs text-danger-ink">{remove.error.message}</p>}
      {adding && <KnowledgeFormDialog defaultType="lesson" stay onClose={() => setAdding(false)} />}
      {editing && <KnowledgeFormDialog entry={editing} onClose={() => setEditing(null)} />}
    </Panel>
  )
}
