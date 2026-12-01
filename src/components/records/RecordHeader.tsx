import { Fragment, type ReactNode } from 'react'
import { Link } from 'react-router'
import { ChevronRight } from 'lucide-react'

interface Crumb {
  label: string
  to?: string
}

interface RecordHeaderProps {
  crumbs: Crumb[]
  /** Record key (e.g. ISS-12); omit for records without one, like tools. */
  recordKey?: string
  title: string
  badges?: ReactNode
  actions?: ReactNode
}

/** Breadcrumb + key/title + badges + actions: the standard top of every record detail page. */
export function RecordHeader({ crumbs, recordKey, title, badges, actions }: RecordHeaderProps) {
  return (
    <>
      <nav className="mb-2 flex flex-wrap items-center gap-1 text-2xs text-fg-subtle" aria-label="Breadcrumb">
        {crumbs.map((c) => (
          <Fragment key={c.label}>
            {c.to ? (
              <Link to={c.to} className="hover:text-accent-strong hover:underline">
                {c.label}
              </Link>
            ) : (
              <span>{c.label}</span>
            )}
            <ChevronRight className="size-3" aria-hidden />
          </Fragment>
        ))}
        <span className="font-medium text-fg-muted">{recordKey ?? title}</span>
      </nav>
      <header className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
            {recordKey && <span className="mr-2 font-mono text-accent-strong">{recordKey}</span>}
            {title}
          </h1>
          {badges && <div className="mt-1.5 flex flex-wrap items-center gap-1.5">{badges}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-start gap-2">{actions}</div>}
      </header>
    </>
  )
}
