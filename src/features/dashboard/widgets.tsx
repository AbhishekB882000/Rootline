import { Link } from 'react-router'
import {
  AlertOctagon,
  Ban,
  Bug,
  CheckCircle2,
  CirclePause,
  CirclePlay,
  Clock,
  ExternalLink,
  FilePlus2,
  FlaskConical,
  GitCommitHorizontal,
  MessageSquare,
  RotateCcw,
  Rocket,
  ShieldCheck,
  Trash2,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import type { ActivityAction } from '@/types'
import type { DashboardData } from '@/services'
import { Badge } from '@/components/ui/Badge'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { EmptyState } from '@/components/ui/EmptyState'
import { RecordRow } from '@/components/ui/RecordRow'
import { ISSUE_SOURCE, ISSUE_STATUS, PRIORITY, SEVERITY, TASK_CATEGORY, TASK_STATUS } from '@/components/ui/badges'
import { ResultBar } from '@/features/validation/ResultBar'
import { entityPath } from '@/lib/entities'
import { dueLabel, formatDate, percent, relativeTime, type DueState } from '@/lib/format'
import { cn } from '@/lib/cn'

const dueTone: Record<DueState, 'danger' | 'major' | 'info' | 'neutral'> = { overdue: 'danger', today: 'major', soon: 'info', later: 'neutral' }

function DueBadge({ iso }: { iso: string }) {
  const { text, state } = dueLabel(iso)
  return <Badge tone={dueTone[state]}>{text}</Badge>
}

export function AttentionList({ items }: { items: DashboardData['needsAttention'] }) {
  if (!items.length) return <EmptyState message="Nothing urgent. Critical field/production issues and overdue items show here." icon={CheckCircle2} />
  return (
    <ul>
      {items.map((i) => (
        <RecordRow
          key={`${i.ref.type}:${i.ref.id}`}
          to={entityPath(i.ref)}
          recordKey={i.key}
          title={i.title}
          detail={<span className={cn(i.reason.startsWith('Overdue') || i.severity === 'critical' ? 'text-danger-ink' : 'text-fg-muted')}>{i.reason}</span>}
          aside={i.severity ? <SpecBadge spec={SEVERITY[i.severity]} /> : <SpecBadge spec={PRIORITY[i.priority]} />}
        />
      ))}
    </ul>
  )
}

export function ResumeList({ items }: { items: DashboardData['resume'] }) {
  if (!items.length) return <EmptyState message="No paused work. Pausing a task asks for a resume note." icon={CirclePause} />
  return (
    <ul>
      {items.map((t) => (
        <RecordRow
          key={t.ref.id}
          to={entityPath(t.ref)}
          recordKey={t.key}
          title={t.title}
          detail={
            <>
              <span className="text-fg">↳ {t.resumeNote}</span>
              {t.pausedAt && <span className="text-fg-subtle"> · paused {relativeTime(t.pausedAt)}</span>}
            </>
          }
          aside={
            <>
              <SpecBadge spec={TASK_CATEGORY[t.category]} />
              {t.status === 'blocked' && <SpecBadge spec={TASK_STATUS.blocked} />}
            </>
          }
        />
      ))}
    </ul>
  )
}

export function WaitingList({ items }: { items: DashboardData['waiting'] }) {
  if (!items.length) return <EmptyState message="Not waiting on anyone." />
  return (
    <ul>
      {items.map((w) => (
        <RecordRow
          key={`${w.ref.type}:${w.ref.id}`}
          to={entityPath(w.ref)}
          recordKey={w.key}
          title={w.title}
          detail={
            <>
              {w.kind === 'fix' ? 'Fix from ' : 'Waiting on '}
              <span className="font-medium text-fg">{w.waitingOn}</span>
              <span className="text-fg-subtle"> · since {relativeTime(w.since)}</span>
            </>
          }
          aside={w.kind === 'fix' ? <SpecBadge spec={ISSUE_STATUS.fix_pending} /> : <Badge tone="warning">Waiting</Badge>}
        />
      ))}
    </ul>
  )
}

export function VerificationList({ items }: { items: DashboardData['awaitingVerification'] }) {
  if (!items.length) return <EmptyState message="No fixes waiting for verification." icon={ShieldCheck} />
  return (
    <ul>
      {items.map((v) => (
        <RecordRow
          key={v.ref.id}
          to={entityPath(v.ref)}
          recordKey={v.key}
          title={v.title}
          detail={
            <>
              {v.chargerModel}
              {v.fixVersion && (
                <>
                  {' · fix in '}
                  <span className="font-mono font-semibold text-fg">FW {v.fixVersion}</span>
                </>
              )}
            </>
          }
          aside={
            <>
              <SpecBadge spec={SEVERITY[v.severity]} />
              <SpecBadge spec={ISSUE_STATUS[v.status]} />
            </>
          }
        />
      ))}
    </ul>
  )
}

export function DeadlineList({ items }: { items: DashboardData['deadlines'] }) {
  if (!items.length) return <EmptyState message="No validation deadlines in the next 14 days." />
  return (
    <ul>
      {items.map((d) => (
        <RecordRow
          key={`${d.ref.type}:${d.ref.id}`}
          to={entityPath(d.ref)}
          recordKey={d.key}
          title={d.title}
          detail={
            d.progress !== undefined ? (
              <span className="flex items-center gap-2">
                <span className="h-1.5 w-28 overflow-hidden rounded-full bg-surface-3">
                  <span className="block h-full rounded-full bg-accent" style={{ width: percent(d.progress) }} />
                </span>
                {percent(d.progress)} executed · due {formatDate(d.dueDate)}
              </span>
            ) : (
              `Validation task · due ${formatDate(d.dueDate)}`
            )
          }
          aside={<DueBadge iso={d.dueDate} />}
        />
      ))}
    </ul>
  )
}

/** Active plans at a glance: overall progress, then every suite. Each suite opens as a filtered case list. */
export function ValidationBoards({ boards }: { boards: DashboardData['validation'] }) {
  if (!boards.length) return <EmptyState message="No active test plans. Create one or import an Excel workbook in Validation." icon={FlaskConical} />
  return (
    <div className="space-y-4">
      {boards.map(({ summary, suites, openQuestions }) => {
        const { plan } = summary
        return (
          <div key={plan.id}>
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <Link to={`/validation/${plan.id}`} className="min-w-0 text-xs font-semibold text-fg hover:text-accent-strong">
                <span className="mr-1.5 font-mono text-2xs text-accent-strong">{plan.key}</span>
                {plan.name}
              </Link>
              <span className="flex flex-wrap items-center gap-x-3 text-2xs text-fg-muted">
                <span>{summary.totalCases} cases</span>
                <span>{percent(summary.progress)} executed</span>
                <span>{percent(summary.passRate)} pass</span>
                {openQuestions > 0 && (
                  <Link to={`/validation/${plan.id}`} className="font-medium text-major-ink hover:underline">
                    {openQuestions} open question{openQuestions === 1 ? '' : 's'}
                  </Link>
                )}
              </span>
            </div>
            <ResultBar counts={summary.counts} className="mt-2" />
            <ul className="mt-3 grid gap-x-4 gap-y-0.5 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
              {suites.map((s) => (
                <li key={s.id}>
                  <Link to={`/validation?tab=cases&plan=${plan.id}&suite=${s.id}`} className="block rounded-sm px-1.5 py-1 hover:bg-surface-2" title={s.name}>
                    <span className="flex items-baseline gap-1.5 text-xs">
                      <span className="shrink-0 font-mono text-2xs font-semibold text-accent-strong">{s.key}</span>
                      <span className="min-w-0 flex-1 truncate text-fg">{s.name}</span>
                      <span className="shrink-0 text-2xs tabular-nums text-fg-muted">{s.totalCases}</span>
                    </span>
                    <ResultBar counts={s.counts} showLegend={false} className="mt-1 [&>div]:h-1" />
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </div>
  )
}

export function OpenIssuesTable({ rows }: { rows: DashboardData['topOpenIssues'] }) {
  if (!rows.length) return <EmptyState message="No open issues." />
  return (
    <table className="w-full table-fixed text-left text-xs">
      <thead>
        <tr className="border-b-2 border-accent text-2xs text-fg-muted">
          <th className="py-1.5 pl-1 font-medium">Issue</th>
          <th className="hidden w-24 py-1.5 font-medium sm:table-cell">Source</th>
          <th className="w-28 py-1.5 font-medium">Status</th>
          <th className="hidden w-20 py-1.5 pr-1 text-right font-medium sm:table-cell">Updated</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id} className="border-b border-border last:border-b-0 hover:bg-surface-2">
            <td className="py-1.5 pl-1">
              <Link to={`/issues/${r.id}`} className="flex items-center gap-2" title={`${SEVERITY[r.severity].label}: ${r.title}`}>
                <span
                  className={cn('size-1.5 shrink-0 rounded-full', r.severity === 'critical' ? 'bg-danger' : r.severity === 'major' ? 'bg-major' : 'bg-warning')}
                  aria-label={SEVERITY[r.severity].label}
                />
                <span className="shrink-0 whitespace-nowrap font-mono text-2xs font-semibold text-accent-strong">{r.key}</span>
                <span className="truncate text-fg">{r.title}</span>
              </Link>
            </td>
            <td className="hidden py-1.5 sm:table-cell">
              <SpecBadge spec={ISSUE_SOURCE[r.source]} />
            </td>
            <td className="py-1.5">
              <SpecBadge spec={ISSUE_STATUS[r.status]} />
            </td>
            <td className="hidden whitespace-nowrap py-1.5 pr-1 text-right text-2xs text-fg-subtle sm:table-cell">{relativeTime(r.updatedAt)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const activityIcon: Record<ActivityAction, LucideIcon> = {
  created: FilePlus2,
  updated: GitCommitHorizontal,
  deleted: Trash2,
  status_changed: GitCommitHorizontal,
  commented: MessageSquare,
  linked: GitCommitHorizontal,
  executed: FlaskConical,
  paused: CirclePause,
  started: CirclePlay,
  resumed: CirclePlay,
  blocked: Ban,
  unblocked: GitCommitHorizontal,
  completed: CheckCircle2,
  time_logged: Clock,
  fix_released: Rocket,
  verified: ShieldCheck,
  closed: CheckCircle2,
  reopened: RotateCcw,
  signed_off: CheckCircle2,
  imported: FilePlus2,
}

const activityTone: Partial<Record<ActivityAction, string>> = {
  closed: 'text-success-ink bg-success-soft',
  verified: 'text-success-ink bg-success-soft',
  reopened: 'text-danger-ink bg-danger-soft',
  deleted: 'text-danger-ink bg-danger-soft',
  fix_released: 'text-accent-strong bg-accent-soft',
  executed: 'text-info-ink bg-info-soft',
}

export function ActivityFeed({ items }: { items: DashboardData['recentActivity'] }) {
  if (!items.length) return <EmptyState message="No activity yet." />
  return (
    <ol className="relative">
      {items.map((e, idx) => {
        const Icon = e.entity.type === 'issue' && e.action === 'created' ? Bug : activityIcon[e.action]
        return (
          <li key={e.id} className="relative flex gap-2.5 pb-2.5 last:pb-0">
            {idx < items.length - 1 && <span className="absolute left-[11px] top-6 bottom-0 w-px bg-border" aria-hidden />}
            <span className={cn('z-10 flex size-6 shrink-0 items-center justify-center rounded-full', activityTone[e.action] ?? 'bg-surface-3 text-fg-muted')}>
              <Icon className="size-3.5" aria-hidden />
            </span>
            <div className="min-w-0 flex-1 text-xs">
              <p className="text-fg">
                {e.subject && (
                  <Link to={e.subject.path} className="mr-1 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                    {e.subject.key}
                  </Link>
                )}
                {e.summary}
              </p>
              <p className="text-2xs text-fg-subtle">
                {e.actor} · {relativeTime(e.at)}
              </p>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export function QuickTools({ tools }: { tools: DashboardData['quickTools'] }) {
  return (
    <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-5">
      {tools.map((t) => (
        <li key={t.id}>
          <Link to={`/tools/${t.id}`} className="group flex h-full items-start gap-2.5 rounded-md border border-border px-2.5 py-2 hover:border-accent">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent-strong">
              <Wrench className="size-3.5" aria-hidden />
            </span>
            <span className="min-w-0">
              <span className="flex items-center gap-1 text-xs font-semibold text-fg group-hover:text-accent-strong">
                <span className="truncate">{t.name}</span>
                {t.integration === 'integrated' && <ExternalLink className="size-3 shrink-0 text-fg-subtle" aria-label="Integrated" />}
              </span>
              <span className="line-clamp-2 text-2xs text-fg-muted">{t.purpose}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function DashboardError({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-md border border-danger/40 bg-danger-soft p-6 text-sm text-danger-ink">
      <AlertOctagon className="size-5" aria-hidden />
      Couldn't load the dashboard.
      <button type="button" onClick={onRetry} className="text-xs font-semibold underline">
        Retry
      </button>
    </div>
  )
}
