import type { ReactNode } from 'react'

interface PageHeaderProps {
  title: string
  /** Small grey line under the title (description, refresh time, record count). */
  meta?: ReactNode
  /** Right-aligned filters or actions. */
  actions?: ReactNode
}

/** Standard module header. Every page starts with this so layouts stay consistent. */
export function PageHeader({ title, meta, actions }: PageHeaderProps) {
  return (
    <header className="mb-3 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">{title}</h1>
        {meta && <div className="mt-1 text-xs text-fg-subtle">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-end gap-2">{actions}</div>}
    </header>
  )
}
