import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { History } from 'lucide-react'
import type { EntityRef } from '@/types'
import { activityService } from '@/services'
import { Panel } from '@/components/ui/Panel'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { anyStatus } from '@/components/ui/badges'
import { formatDateTime, relativeTime } from '@/lib/format'
import { queryKeys } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'

/**
 * Chronological timeline for one record, including events from linked records that reference it.
 * `bare`: without the panel around it (inside another panel).
 */
export function ActivityTimeline({ entity, bare = false }: { entity: EntityRef; bare?: boolean }) {
  const { data = [], isPending } = useQuery({
    queryKey: queryKeys.activity(entity),
    queryFn: () => activityService.forEntity(entity),
  })

  const timeline =
      isPending ? (
        <div className="h-24 animate-pulse rounded bg-surface-2" />
      ) : data.length === 0 ? (
        <EmptyState message="No activity recorded yet." icon={History} />
      ) : (
        <ol>
          {data.map((e, idx) => {
            const isSelf = e.entity.type === entity.type && e.entity.id === entity.id
            return (
              <li key={e.id} className="relative flex gap-3 pb-3 last:pb-0">
                {idx < data.length - 1 && <span className="absolute bottom-0 left-[5px] top-4 w-px bg-border" aria-hidden />}
                <span
                  className={cn('mt-1 size-[11px] shrink-0 rounded-full border-2', isSelf ? 'border-accent bg-surface' : 'border-border-strong bg-surface-3')}
                  aria-hidden
                />
                <div className="min-w-0 flex-1">
                  <p className="text-xs text-fg">
                    {!isSelf && e.subject && (
                      <Link to={e.subject.path} className="mr-1 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                        {e.subject.key}
                      </Link>
                    )}
                    {e.summary}
                  </p>
                  <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-2xs text-fg-subtle">
                    <span title={formatDateTime(e.at)}>{relativeTime(e.at)}</span>· {e.actor}
                    {e.to && <SpecBadge spec={anyStatus(e.to)} />}
                  </p>
                </div>
              </li>
            )
          })}
        </ol>
      )
  return bare ? (
    timeline
  ) : (
    <Panel title="Activity Timeline" info="Every change to this record, oldest first">
      {timeline}
    </Panel>
  )
}
