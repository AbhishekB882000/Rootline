import { useState } from 'react'
import { Bookmark, BookmarkPlus, X } from 'lucide-react'
import { CURRENT_USER } from '@/services'
import { readStoredJson, writeStored } from '@/lib/storage'
import { STORAGE_KEYS } from '@/config'
import { cn } from '@/lib/cn'

interface SavedFilter {
  name: string
  query: string
}

const STORAGE_KEY = STORAGE_KEYS.savedIssueFilters

/** Built-in views; user views are stored per browser until the backend exists. */
const PRESETS: SavedFilter[] = [
  { name: 'All open', query: '' },
  { name: 'Critical', query: 'severity=critical' },
  { name: 'Awaiting verification', query: 'status=fix_available%2Cverifying' },
  { name: 'Mine', query: new URLSearchParams({ owner: CURRENT_USER }).toString() },
  { name: 'Reopened', query: 'status=reopened' },
  { name: 'Recently closed', query: 'status=closed' },
]

const isSavedList = (v: unknown): v is SavedFilter[] =>
  Array.isArray(v) && v.every((x) => typeof x === 'object' && x !== null && 'name' in x && 'query' in x)

interface SavedFiltersProps {
  current: string
  onApply: (query: string) => void
}

export function SavedFilters({ current, onApply }: SavedFiltersProps) {
  const [custom, setCustom] = useState<SavedFilter[]>(() => readStoredJson(STORAGE_KEY, isSavedList, []))
  const [naming, setNaming] = useState(false)
  const [name, setName] = useState('')

  const persist = (next: SavedFilter[]) => {
    setCustom(next)
    writeStored(STORAGE_KEY, JSON.stringify(next))
  }

  const save = () => {
    const trimmed = name.trim()
    if (!trimmed) return
    persist([...custom.filter((f) => f.name !== trimmed), { name: trimmed, query: current }])
    setNaming(false)
    setName('')
  }

  const chip = (f: SavedFilter, removable: boolean) => {
    const active = f.query === current
    return (
      <span
        key={`${removable ? 'c' : 'p'}:${f.name}`}
        className={cn(
          'inline-flex h-6 items-center gap-1 rounded-full border px-2.5 text-2xs font-medium transition-colors',
          active ? 'border-accent bg-accent-soft text-accent-strong' : 'border-border-strong text-fg-muted hover:border-accent hover:text-fg',
        )}
      >
        <button type="button" onClick={() => onApply(f.query)}>
          {f.name}
        </button>
        {removable && (
          <button type="button" onClick={() => persist(custom.filter((c) => c.name !== f.name))} aria-label={`Delete saved filter ${f.name}`} className="hover:text-danger-ink">
            <X className="size-3" />
          </button>
        )}
      </span>
    )
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <Bookmark className="size-3.5 text-fg-subtle" aria-label="Saved filters" />
      {PRESETS.map((f) => chip(f, false))}
      {custom.map((f) => chip(f, true))}
      {naming ? (
        <form
          className="flex items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault()
            save()
          }}
        >
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => !name && setNaming(false)}
            placeholder="View name"
            className="h-6 w-32 rounded-full border border-accent bg-surface px-2.5 text-2xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring"
          />
        </form>
      ) : (
        <button
          type="button"
          onClick={() => setNaming(true)}
          className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-2xs font-medium text-accent-strong hover:bg-accent-soft"
        >
          <BookmarkPlus className="size-3.5" aria-hidden />
          Save view
        </button>
      )}
    </div>
  )
}
