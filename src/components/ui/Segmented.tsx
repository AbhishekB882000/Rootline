import { cn } from '@/lib/cn'

interface SegmentedProps<V extends string> {
  value: V
  onChange: (value: V) => void
  options: { value: V; label: string; count?: number }[]
  ariaLabel: string
}

/** Underlined tab row (Harmony-style), used for lenses like issue source. */
export function Segmented<V extends string>({ value, onChange, options, ariaLabel }: SegmentedProps<V>) {
  return (
    <div role="tablist" aria-label={ariaLabel} className="flex gap-4 overflow-x-auto overflow-y-hidden border-b border-border">
      {options.map((o) => {
        const active = o.value === value
        return (
          <button
            key={o.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(o.value)}
            className={cn(
              '-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-0.5 pb-2 pt-1 text-xs font-medium transition-colors',
              active ? 'border-accent text-accent-strong' : 'border-transparent text-fg-muted hover:text-fg',
            )}
          >
            {o.label}
            {o.count !== undefined && (
              <span className={cn('rounded-full px-1.5 text-2xs tabular-nums', active ? 'bg-accent-soft' : 'bg-surface-3')}>{o.count}</span>
            )}
          </button>
        )
      })}
    </div>
  )
}
