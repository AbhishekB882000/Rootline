import { Link } from 'react-router'
import { Panel } from '@/components/ui/Panel'
import { EmptyState } from '@/components/ui/EmptyState'

export function DetailSkeleton({ label }: { label: string }) {
  return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label={label} />
}

export function RecordNotFound({ what, id, backTo, backLabel }: { what: string; id: string; backTo: string; backLabel: string }) {
  return (
    <Panel>
      <EmptyState message={`${what} "${id}" was not found.`} />
      <p className="text-center">
        <Link to={backTo} className="text-xs font-medium text-accent-strong hover:underline">
          {backLabel}
        </Link>
      </p>
    </Panel>
  )
}
