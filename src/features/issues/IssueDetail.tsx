import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { CheckSquare, ChevronRight, FileText, Image, Paperclip, ScrollText, Square, Waves } from 'lucide-react'
import type { EvidenceKind, Issue } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { ISSUE_SOURCE, ISSUE_STATUS, PRIORITY, SEVERITY } from '@/components/ui/badges'
import { formatDate, formatDateTime, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useIssue, useToggleIssueAction } from './hooks'
import { IssueLifecycle } from './IssueLifecycle'
import { StatusActions } from './StatusActions'

const evidenceIcon: Record<EvidenceKind, typeof FileText> = {
  log: ScrollText,
  screenshot: Image,
  trace: Waves,
  capture: Waves,
  photo: Image,
  report: FileText,
}

function Fact({ label, children, mono }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-2xs text-fg-subtle">{label}</dt>
      <dd className={cn('truncate text-xs font-medium text-fg', mono && 'font-mono')}>{children}</dd>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">{title}</h3>
      {children}
    </section>
  )
}

function ActionsChecklist({ issue }: { issue: Issue }) {
  const toggle = useToggleIssueAction(issue.id)
  if (!issue.actions.length) return <p className="text-xs text-fg-subtle">No actions yet.</p>
  return (
    <ul className="space-y-1">
      {issue.actions.map((a) => (
        <li key={a.id}>
          <button
            type="button"
            onClick={() => toggle.mutate(a.id)}
            disabled={toggle.isPending}
            className="flex w-full items-start gap-2 rounded-sm px-1 py-1 text-left hover:bg-surface-2"
          >
            {a.done ? <CheckSquare className="mt-px size-3.5 shrink-0 text-accent-strong" /> : <Square className="mt-px size-3.5 shrink-0 text-fg-subtle" />}
            <span className={cn('flex-1 text-xs', a.done ? 'text-fg-subtle line-through' : 'text-fg')}>{a.text}</span>
            <span className="shrink-0 text-2xs text-fg-subtle">
              {a.owner}
              {a.dueDate && !a.done && ` · due ${formatDate(a.dueDate)}`}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}

function IssueBody({ issue }: { issue: Issue }) {
  return (
    <>
      <nav className="mb-2 flex items-center gap-1 text-2xs text-fg-subtle" aria-label="Breadcrumb">
        <Link to="/issues" className="hover:text-accent-strong hover:underline">
          Issues
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <span className="font-medium text-fg-muted">{issue.key}</span>
      </nav>

      <header className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
            <span className="mr-2 font-mono text-accent-strong">{issue.key}</span>
            {issue.title}
          </h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <SpecBadge spec={ISSUE_STATUS[issue.status]} />
            <SpecBadge spec={SEVERITY[issue.severity]} />
            <SpecBadge spec={PRIORITY[issue.priority]} />
            <SpecBadge spec={ISSUE_SOURCE[issue.source]} />
            {issue.tags.map((t) => (
              <Badge key={t}>#{t}</Badge>
            ))}
          </div>
        </div>
        <StatusActions issue={issue} />
      </header>

      <Panel className="mb-3">
        <IssueLifecycle status={issue.status} />
      </Panel>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Summary">
            <p className="text-xs leading-relaxed text-fg">{issue.description}</p>
            <dl className="mt-3 grid grid-cols-2 gap-3 rounded-md bg-surface-2 p-2.5 sm:grid-cols-5">
              <Fact label="Product">{issue.product}</Fact>
              <Fact label="Charger model">{issue.chargerModel}</Fact>
              <Fact label="HW revision">{issue.hwRevision}</Fact>
              <Fact label="Found on FW" mono>
                {issue.firmwareVersion}
              </Fact>
              <Fact label="Fix version" mono>
                {issue.fixVersion ?? '—'}
              </Fact>
            </dl>
            <div className="mt-3">
              <Section title="Impact">
                <p className="text-xs text-fg">{issue.impact}</p>
              </Section>
            </div>
          </Panel>

          <Panel title="Reproduction">
            <div className="space-y-3">
              <Section title="Steps">
                <ol className="list-decimal space-y-0.5 pl-5 text-xs text-fg">
                  {issue.reproSteps.map((s, i) => (
                    <li key={i}>{s}</li>
                  ))}
                </ol>
              </Section>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="rounded-md border border-success/30 bg-success-soft/50 p-2.5">
                  <p className="text-2xs font-semibold uppercase tracking-wider text-success-ink">Expected</p>
                  <p className="mt-0.5 text-xs text-fg">{issue.expected}</p>
                </div>
                <div className="rounded-md border border-danger/30 bg-danger-soft/50 p-2.5">
                  <p className="text-2xs font-semibold uppercase tracking-wider text-danger-ink">Actual</p>
                  <p className="mt-0.5 text-xs text-fg">{issue.actual}</p>
                </div>
              </div>
            </div>
          </Panel>

          <div className="grid gap-3 lg:grid-cols-2">
            <Panel title="Root Cause">
              {issue.rootCause ? (
                <p className="text-xs leading-relaxed text-fg">{issue.rootCause}</p>
              ) : (
                <p className="text-xs text-fg-subtle">Not identified yet.</p>
              )}
            </Panel>
            <Panel title="Verification">
              {issue.verification ? (
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <Badge tone={issue.verification.outcome === 'pass' ? 'success' : issue.verification.outcome === 'fail' ? 'danger' : 'warning'}>
                      {issue.verification.outcome.toUpperCase()}
                    </Badge>
                    <span className="font-mono text-xs text-fg">FW {issue.verification.firmwareVersion}</span>
                    <span className="text-2xs text-fg-subtle">{formatDate(issue.verification.verifiedAt)}</span>
                  </div>
                  <p className="text-xs text-fg">{issue.verification.notes}</p>
                </div>
              ) : (
                <p className="text-xs text-fg-subtle">{issue.fixVersion ? `Awaiting retest on FW ${issue.fixVersion}.` : 'No fix to verify yet.'}</p>
              )}
            </Panel>
          </div>

          <Panel title="Actions" actions={<span className="text-2xs text-fg-subtle">{issue.actions.filter((a) => a.done).length}/{issue.actions.length} done</span>}>
            <ActionsChecklist issue={issue} />
          </Panel>

          <Panel title="Evidence" actions={<span className="text-2xs text-fg-subtle">{issue.evidence.length}</span>}>
            {issue.evidence.length === 0 ? (
              <EmptyState message="No logs, traces or screenshots attached." icon={Paperclip} />
            ) : (
              <ul className="grid gap-2 sm:grid-cols-2">
                {issue.evidence.map((ev) => {
                  const Icon = evidenceIcon[ev.kind]
                  return (
                    <li key={ev.id} className="flex items-start gap-2 rounded-md border border-border p-2">
                      <span className="flex size-7 shrink-0 items-center justify-center rounded bg-surface-3 text-fg-muted">
                        <Icon className="size-3.5" aria-hidden />
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate font-mono text-2xs font-semibold text-fg">{ev.name}</span>
                        <span className="block text-2xs text-fg-subtle">
                          {ev.kind} · {formatDate(ev.addedAt)}
                          {ev.note && ` · ${ev.note}`}
                        </span>
                      </span>
                    </li>
                  )
                })}
              </ul>
            )}
          </Panel>
        </div>

        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3">
              <Fact label="Owner">{issue.owner}</Fact>
              <Fact label="Source">{ISSUE_SOURCE[issue.source].label}</Fact>
              <Fact label="Created">
                <span title={formatDateTime(issue.createdAt)}>{formatDate(issue.createdAt)}</span>
              </Fact>
              <Fact label="Updated">
                <span title={formatDateTime(issue.updatedAt)}>{relativeTime(issue.updatedAt)}</span>
              </Fact>
              {issue.closedAt && <Fact label="Closed">{formatDate(issue.closedAt)}</Fact>}
            </dl>
          </Panel>
          <LinkedRecords refs={issue.links} owner={{ type: 'issue', id: issue.id }} />
          <ActivityTimeline entity={{ type: 'issue', id: issue.id }} />
        </aside>
      </div>
    </>
  )
}

export function IssueDetail({ id }: { id: string }) {
  const { data: issue, isPending, isError } = useIssue(id)
  if (isPending) return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label="Loading issue" />
  if (isError)
    return (
      <Panel>
        <EmptyState message={`Issue "${id}" was not found.`} />
        <p className="text-center">
          <Link to="/issues" className="text-xs font-medium text-accent-strong hover:underline">
            Back to Issues
          </Link>
        </p>
      </Panel>
    )
  return <IssueBody issue={issue} />
}
