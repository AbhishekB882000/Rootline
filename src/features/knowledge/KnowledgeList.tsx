import { Link } from 'react-router'
import { BookOpen, FilterX, Plus } from 'lucide-react'
import type { KnowledgeType } from '@/types'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { SearchInput } from '@/components/ui/SearchInput'
import { Segmented } from '@/components/ui/Segmented'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { KNOWLEDGE_TYPE } from '@/components/ui/badges'
import { relativeTime } from '@/lib/format'
import { useUrlParams } from '@/lib/useUrlParams'
import { cn } from '@/lib/cn'
import { useKnowledge, useKnowledgeCounts, useKnowledgeProducts } from './hooks'

const PAGE_SIZE = 20
type TypeLens = KnowledgeType | 'all'

/** Searchable across title, summary, body, tags and firmware versions. */
export function KnowledgeList({ onCreate }: { onCreate: () => void }) {
  const { get, page, set, clear } = useUrlParams()
  const search = get('q')
  const product = get('product')
  const type = (get('type') || 'all') as TypeLens
  const base = { search: search || undefined, product: product || undefined }
  const { data, isPending, isFetching } = useKnowledge({ ...base, type: type === 'all' ? undefined : type, offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE })
  const { data: counts } = useKnowledgeCounts(base)
  const { data: products = [] } = useKnowledgeProducts()

  const lenses: { value: TypeLens; label: string; count?: number }[] = [
    { value: 'all', label: 'All', count: counts?.all },
    ...(Object.keys(KNOWLEDGE_TYPE) as KnowledgeType[]).map((t) => ({ value: t, label: KNOWLEDGE_TYPE[t].label, count: counts?.[t] })),
  ]

  return (
    <>
      <PageHeader
        title="Knowledge Base"
        meta="RCAs, known issues, troubleshooting, firmware behaviour, procedures and lessons, linked to the records they came from"
        actions={
          <Button variant="primary" size="sm" onClick={onCreate}>
            <Plus className="size-3.5" aria-hidden />
            New Entry
          </Button>
        }
      />
      <Panel bodyClassName="p-0">
        <div className="space-y-2.5 px-3 pt-3">
          <Segmented ariaLabel="Entry type" value={type} onChange={(t) => set({ type: t === 'all' ? '' : t })} options={lenses} />
          <div className="flex flex-wrap items-center gap-2">
            <SearchInput value={search} onChange={(q) => set({ q })} placeholder="Search symptoms, error codes, FW versions, tags…" className="w-full sm:w-96" />
            <FilterSelect aria-label="Product" placeholder="All products" options={products.map((p) => ({ value: p, label: p }))} value={product} onChange={(e) => set({ product: e.target.value })} className="w-44" />
            {(search || product || type !== 'all') && (
              <button type="button" onClick={() => clear()} className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline">
                <FilterX className="size-3.5" aria-hidden />
                Clear
              </button>
            )}
          </div>
        </div>

        <ul className={cn('mt-2 border-t border-border', isFetching && !isPending && 'opacity-70')}>
          {isPending && <li className="m-3 h-24 animate-pulse rounded bg-surface-2" />}
          {data?.items.map((k) => (
            <li key={k.id} className="border-b border-border last:border-b-0">
              <Link to={`/knowledge/${k.id}`} className="block px-3 py-2.5 hover:bg-surface-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-2xs font-semibold text-accent-strong">{k.key}</span>
                  <SpecBadge spec={KNOWLEDGE_TYPE[k.type]} />
                  <span className="text-xs font-semibold text-fg">{k.title}</span>
                </div>
                <p className="mt-0.5 line-clamp-2 text-xs text-fg-muted">{k.summary}</p>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-2xs text-fg-subtle">
                  {k.products.join(', ')}
                  {k.firmwareVersions.length > 0 && <span className="font-mono">· FW {k.firmwareVersions.join(', ')}</span>}
                  {k.tags.map((t) => (
                    <Badge key={t}>#{t}</Badge>
                  ))}
                  <span className="ml-auto">
                    {k.author} · {relativeTime(k.updatedAt)}
                  </span>
                </div>
              </Link>
            </li>
          ))}
        </ul>
        {data?.items.length === 0 && (
          <div className="py-6">
            <EmptyState message="Nothing found. If you solve it, write it up with New Entry." icon={BookOpen} />
          </div>
        )}
        {data && data.total > 0 && (
          <div className="border-t border-border px-3 pb-2">
            <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(p) => set({ page: String(p) })} />
          </div>
        )}
      </Panel>
    </>
  )
}
