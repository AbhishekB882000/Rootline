import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { cn } from '@/lib/cn'

interface MultiSelectProps<V extends string> {
  label: string
  options: { value: V; label: string }[]
  value: V[]
  onChange: (value: V[]) => void
}

/** Compact dropdown with checkboxes, for filter bars. */
export function MultiSelect<V extends string>({ label, options, value, onChange }: MultiSelectProps<V>) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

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

  const toggle = (v: V) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v])
  const summary = value.length === 0 ? 'All' : value.length === 1 ? options.find((o) => o.value === value[0])?.label : `${value.length} selected`

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className={cn(
          'flex h-7 items-center gap-1.5 rounded-sm border bg-surface pl-2 pr-1.5 text-xs',
          value.length ? 'border-accent text-fg' : 'border-border-strong text-fg-muted',
        )}
      >
        <span className="text-fg-subtle">{label}:</span>
        <span className="font-medium">{summary}</span>
        <ChevronDown className="size-3.5 text-fg-muted" aria-hidden />
      </button>
      {open && (
        <div className="absolute left-0 top-8 z-30 min-w-44 rounded-md border border-border bg-surface p-1 shadow-pop" role="listbox" aria-multiselectable>
          {options.map((o) => {
            const checked = value.includes(o.value)
            return (
              <button
                key={o.value}
                type="button"
                role="option"
                aria-selected={checked}
                onClick={() => toggle(o.value)}
                className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-xs text-fg hover:bg-surface-2"
              >
                <span className={cn('flex size-3.5 items-center justify-center rounded-[3px] border', checked ? 'border-accent bg-accent text-accent-fg' : 'border-border-strong')}>
                  {checked && <Check className="size-3" strokeWidth={3} />}
                </span>
                {o.label}
              </button>
            )
          })}
          {value.length > 0 && (
            <button type="button" onClick={() => onChange([])} className="mt-1 w-full border-t border-border px-2 pt-1.5 pb-1 text-left text-2xs font-medium text-accent-strong">
              Clear
            </button>
          )}
        </div>
      )}
    </div>
  )
}
