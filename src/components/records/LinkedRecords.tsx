import { useDeferredValue, useState } from 'react'
import { Link } from 'react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link2, Plus, X } from 'lucide-react'
import type { EntityRef } from '@/types'
import { linksService, searchService, type LinkedRecord } from '@/services'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { SearchInput } from '@/components/ui/SearchInput'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { EmptyState } from '@/components/ui/EmptyState'
import { anyStatus } from '@/components/ui/badges'
import { invalidateRecords, queryKeys } from '@/lib/queryKeys'

const sameRef = (a: EntityRef, b: EntityRef) => a.type === b.type && a.id === b.id

function groupByType(records: LinkedRecord[]): [string, LinkedRecord[]][] {
  const groups = new Map<string, LinkedRecord[]>()
  for (const r of records) groups.set(r.typeLabel, [...(groups.get(r.typeLabel) ?? []), r])
  return [...groups.entries()]
}

function LinkPicker({ owner, existing, onClose }: { owner: EntityRef; existing: EntityRef[]; onClose: () => void }) {
  const client = useQueryClient()
  const [query, setQuery] = useState('')
  const deferred = useDeferredValue(query.trim())
  const { data = [], isFetching } = useQuery({ queryKey: queryKeys.search(deferred), queryFn: () => searchService.search(deferred), enabled: deferred.length >= 2 })
  const link = useMutation({
    mutationFn: (target: EntityRef) => linksService.link(owner, target),
    onSuccess: () => invalidateRecords(client).then(onClose),
  })
  const results = data.filter((r) => !sameRef(r.ref, owner) && !existing.some((e) => sameRef(e, r.ref)))

  return (
    <Modal title="Link a record" description="Links work both ways: the other record will show this one too." onClose={onClose}>
      <SearchInput value={query} onChange={setQuery} placeholder="Search by key or title (min. 2 characters)…" className="w-full" autoFocus />
      <ul className="mt-2 max-h-72 overflow-y-auto">
        {deferred.length >= 2 && !isFetching && results.length === 0 && <li className="py-4 text-center text-xs text-fg-subtle">No matching records.</li>}
        {results.map((r) => (
          <li key={`${r.ref.type}:${r.ref.id}`}>
            <button
              type="button"
              disabled={link.isPending}
              onClick={() => link.mutate(r.ref)}
              className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left hover:bg-surface-2"
            >
              <span className="w-20 shrink-0 text-2xs text-fg-subtle">{r.typeLabel}</span>
              <span className="w-16 shrink-0 truncate font-mono text-2xs font-semibold text-accent-strong">{r.key}</span>
              <span className="min-w-0 flex-1 truncate text-xs text-fg">{r.title}</span>
            </button>
          </li>
        ))}
      </ul>
      {link.isError && <p className="mt-2 text-2xs text-danger-ink">{link.error.message}</p>}
    </Modal>
  )
}

interface LinkedRecordsProps {
  refs: EntityRef[]
  /** The record this panel belongs to. When set, links can be added and removed. */
  owner?: EntityRef
}

/** "Linked records" panel shown on every detail page. */
export function LinkedRecords({ refs, owner }: LinkedRecordsProps) {
  const client = useQueryClient()
  const [picking, setPicking] = useState(false)
  const { data = [], isPending } = useQuery({
    queryKey: queryKeys.links(refs),
    queryFn: () => linksService.resolve(refs),
  })
  const unlink = useMutation({
    mutationFn: (target: EntityRef) => (owner ? linksService.unlink(owner, target) : Promise.resolve()),
    onSuccess: () => invalidateRecords(client),
  })

  return (
    <Panel
      title="Linked Records"
      info="Records connected to this one across modules"
      actions={
        <>
          <span className="text-2xs text-fg-subtle">{refs.length}</span>
          {owner && (
            <Button size="sm" variant="ghost" onClick={() => setPicking(true)}>
              <Plus className="size-3.5" aria-hidden />
              Link
            </Button>
          )}
        </>
      }
    >
      {isPending ? (
        <div className="h-20 animate-pulse rounded bg-surface-2" />
      ) : data.length === 0 ? (
        <EmptyState message="No linked records." icon={Link2} />
      ) : (
        <div className="space-y-3">
          {groupByType(data).map(([type, records]) => (
            <div key={type}>
              <p className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">{type}</p>
              <ul className="space-y-1">
                {records.map((r) => (
                  <li key={`${r.ref.type}:${r.ref.id}`} className="group flex items-center gap-1">
                    <Link to={r.path} className="flex min-w-0 flex-1 items-center gap-2 rounded-sm px-1 py-1 hover:bg-surface-2">
                      <span className="w-16 shrink-0 truncate font-mono text-2xs font-semibold text-accent-strong">{r.key}</span>
                      <span className="min-w-0 flex-1 truncate text-xs text-fg group-hover:text-accent-strong">{r.title}</span>
                      {r.status && <SpecBadge spec={anyStatus(r.status)} />}
                    </Link>
                    {owner && (
                      <button
                        type="button"
                        onClick={() => unlink.mutate(r.ref)}
                        disabled={unlink.isPending}
                        className="rounded p-0.5 text-fg-subtle opacity-0 hover:bg-surface-2 hover:text-danger-ink focus:opacity-100 group-hover:opacity-100"
                        aria-label={`Unlink ${r.key}`}
                        title={`Unlink ${r.key}`}
                      >
                        <X className="size-3.5" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {picking && owner && <LinkPicker owner={owner} existing={refs} onClose={() => setPicking(false)} />}
    </Panel>
  )
}
