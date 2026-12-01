import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'
import { ChevronDown } from 'lucide-react'
import { cn } from '@/lib/cn'

const control =
  'w-full rounded-sm border border-border-strong bg-surface px-2 text-xs text-fg outline-none placeholder:text-fg-subtle focus:border-accent focus:ring-2 focus:ring-ring'

interface FieldProps {
  label: string
  required?: boolean
  hint?: string
  className?: string
  children: (id: string) => ReactNode
}

/** Label + control wrapper; passes a generated id to the control. */
export function Field({ label, required, hint, className, children }: FieldProps) {
  const id = useId()
  return (
    <div className={cn('flex flex-col gap-1', className)}>
      <label htmlFor={id} className="text-2xs font-medium text-fg-muted">
        {label}
        {required && <span className="text-danger-ink"> *</span>}
      </label>
      {children(id)}
      {hint && <p className="text-2xs text-fg-subtle">{hint}</p>}
    </div>
  )
}

export function TextInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn(control, 'h-8', className)} {...props} />
}

export function TextArea({ className, rows = 3, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={rows} className={cn(control, 'resize-y py-1.5 leading-relaxed', className)} {...props} />
}

interface SuggestInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'list'> {
  id: string
  value: string
  onChange: (value: string) => void
  /** Offered as a dropdown; free text is still allowed. */
  suggestions: string[]
}

/** Text input with suggestions from earlier records (native datalist). */
export function SuggestInput({ id, value, onChange, suggestions, ...props }: SuggestInputProps) {
  return (
    <>
      <TextInput id={id} list={`${id}-list`} value={value} onChange={(e) => onChange(e.target.value)} autoComplete="off" {...props} />
      <datalist id={`${id}-list`}>
        {suggestions.map((s) => (
          <option key={s} value={s} />
        ))}
      </datalist>
    </>
  )
}

interface SelectInputProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'children'> {
  options: { value: string; label: string }[]
  placeholder?: string
}

export function SelectInput({ options, placeholder, className, ...props }: SelectInputProps) {
  return (
    <div className="relative">
      <select className={cn(control, 'h-8 appearance-none pr-7', className)} {...props}>
        {placeholder !== undefined && <option value="">{placeholder}</option>}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2 top-1/2 size-3.5 -translate-y-1/2 text-fg-muted" aria-hidden />
    </div>
  )
}
