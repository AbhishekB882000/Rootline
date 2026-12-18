import { useDeferredValue, useId, useMemo, useState, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { BookPlus, Bug, CornerDownLeft, Factory, FileText, ListPlus, MapPin, Search, type LucideIcon } from 'lucide-react'
import { NAV_MODULES } from '@/config/navigation'
import { searchService } from '@/services'
import { Kbd } from '@/components/ui/Kbd'
import { cn } from '@/lib/cn'

interface CommandPaletteProps {
  onClose: () => void
}

interface PaletteItem {
  id: string
  icon: LucideIcon
  title: string
  subtitle: string
  path: string
  group: 'Create' | 'Records' | 'Go to'
}

const CREATE_ACTIONS: PaletteItem[] = [
  { id: 'create-task', icon: ListPlus, title: 'New task', subtitle: 'Planned work or an interruption', path: '/tasks?new=1', group: 'Create' },
  { id: 'create-issue', icon: Bug, title: 'New issue', subtitle: 'Capture a bug from validation, production or the field', path: '/issues?new=1', group: 'Create' },
  { id: 'create-field', icon: MapPin, title: 'New field case', subtitle: 'Site investigation', path: '/field?new=1', group: 'Create' },
  { id: 'create-production', icon: Factory, title: 'New production case', subtitle: 'Failure seen on the line', path: '/production?new=1', group: 'Create' },
  { id: 'create-kb', icon: BookPlus, title: 'New knowledge entry', subtitle: 'RCA, known issue, troubleshooting, procedure…', path: '/knowledge?new=1', group: 'Create' },
]

/**
 * Global search + jump palette (Ctrl/Cmd+K). Mounted only while open, so state resets each time.
 * Searches records through the service layer; quick-create plugs in with the Tasks/Issues modules.
 */
export function CommandPalette({ onClose }: CommandPaletteProps) {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const listId = useId()
  const deferredQuery = useDeferredValue(query.trim())

  const { data: records = [] } = useQuery({
    queryKey: ['search', deferredQuery],
    queryFn: () => searchService.search(deferredQuery),
    enabled: deferredQuery.length >= 2,
  })

  const items = useMemo<PaletteItem[]>(() => {
    const q = query.trim().toLowerCase()
    const modules = NAV_MODULES.filter((m) => !q || `${m.label} ${m.description}`.toLowerCase().includes(q)).map((m) => ({
      id: m.id,
      icon: m.icon,
      title: m.label,
      subtitle: m.description,
      path: m.path,
      group: 'Go to' as const,
    }))
    const recordItems = q.length >= 2
      ? records.map((r) => ({
          id: `${r.ref.type}:${r.ref.id}`,
          icon: FileText,
          title: `${r.key} · ${r.title}`,
          subtitle: r.typeLabel,
          path: r.path,
          group: 'Records' as const,
        }))
      : []
    const creates = CREATE_ACTIONS.filter((c) => !q || c.title.toLowerCase().includes(q) || 'new create'.includes(q))
    return [...creates, ...recordItems, ...modules]
  }, [query, records])

  const select = (index: number) => {
    const target = items[index]
    if (!target) return
    navigate(target.path)
    onClose()
  }

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActiveIndex((i) => Math.min(i + 1, items.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActiveIndex((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      select(activeIndex)
    } else if (e.key === 'Escape') {
      onClose()
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/40 px-4 pt-[12vh]" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className="w-full max-w-xl overflow-hidden rounded-lg border border-border bg-surface shadow-pop"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-border px-3">
          <Search className="size-4 text-fg-subtle" aria-hidden />
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={onKeyDown}
            placeholder="Search issues, tasks, test cases, knowledge… or jump to a module"
            className="h-11 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle"
            aria-label="Search"
            role="combobox"
            aria-expanded={items.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={items[activeIndex] ? `${listId}-${activeIndex}` : undefined}
          />
          <Kbd>Esc</Kbd>
        </div>

        <ul id={listId} className="max-h-96 overflow-y-auto p-1.5" role="listbox" aria-label="Results">
          {items.length === 0 && <li className="px-3 py-6 text-center text-sm text-fg-subtle">No matches</li>}
          {items.map((item, i) => (
            <li key={item.id} id={`${listId}-${i}`} role="option" aria-selected={i === activeIndex}>
              {(i === 0 || items[i - 1].group !== item.group) && (
                <p className="px-2.5 pb-1 pt-2 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">{item.group}</p>
              )}
              <button
                type="button"
                onMouseEnter={() => setActiveIndex(i)}
                onClick={() => select(i)}
                className={cn('flex w-full items-center gap-3 rounded-md px-2.5 py-2 text-left', i === activeIndex ? 'bg-surface-2' : 'hover:bg-surface-2')}
              >
                <item.icon className="size-4 shrink-0 text-fg-muted" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-fg">{item.title}</span>
                  <span className="block truncate text-xs text-fg-subtle">{item.subtitle}</span>
                </span>
                {i === activeIndex && <CornerDownLeft className="size-3.5 text-fg-subtle" aria-hidden />}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
