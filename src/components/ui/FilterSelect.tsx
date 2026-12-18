import { useId, type SelectHTMLAttributes } from 'react'
import { ChevronDown } from 'lucide-react'
import { cn } from '@/lib/cn'

interface FilterSelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'children'> {
  label?: string
  options: { value: string; label: string }[]
  placeholder?: string
}

/** Compact labelled dropdown used in page headers and panel headers. */
export function FilterSelect({ label, options, placeholder = 'Select', className, ...props }: FilterSelectProps) {
  const id = useId()
  return (
    <div className={cn('flex flex-col', className)}>
      {label && (
        <label htmlFor={id} className="mb-0.5 text-2xs text-fg-muted">
          {label}
        </label>
      )}
      <div className="relative">
        <select
          id={id}
          className="h-7 w-full min-w-32 appearance-none rounded-sm border border-border-strong bg-surface pl-2 pr-7 text-xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring"
          {...props}
        >
          <option value="">{placeholder}</option>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <ChevronDown className="pointer-events-none absolute right-2 top-1/2 size-3.5 -translate-y-1/2 text-fg-muted" aria-hidden />
      </div>
    </div>
  )
}
