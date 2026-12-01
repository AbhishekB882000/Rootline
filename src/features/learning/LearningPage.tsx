import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, Bot, GraduationCap, Plus, Repeat } from 'lucide-react'
import { learningService, type WeekLoad } from '@/services'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { TextInput } from '@/components/ui/form'
import { EXECUTION_RESULT, ISSUE_STATUS, KNOWLEDGE_TYPE, PRIORITY, TASK_STATUS } from '@/components/ui/badges'
import { dueLabel, formatDate, hours, percent, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useCreateTask } from '@/features/tasks/hooks'
import { dueTone } from '@/features/tasks/due'

function useLearning() {
  return useQuery({ queryKey: ['tasks', 'learning-overview'], queryFn: () => learningService.overview() })
}

const LOAD_SERIES = [
  { key: 'plannedHours', label: 'Planned', color: 'var(--chart-1)' },
  { key: 'unplannedHours', label: 'Unplanned', color: 'var(--chart-2)' },
] as const

/** Planned vs unplanned hours per week, as stacked rows with direct labels (same tokens as the dashboard chart). */
function InterruptionTrend({ weeks }: { weeks: WeekLoad[] }) {
  const max = Math.max(1, ...weeks.map((w) => w.plannedHours + w.unplannedHours))
  return (
    <>
      <div className="mb-2 flex gap-3 text-2xs text-fg-muted">
        {LOAD_SERIES.map((s) => (
          <span key={s.key} className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm" style={{ background: s.color }} aria-hidden />
            {s.label}
          </span>
        ))}
      </div>
      <ul className="space-y-2">
        {weeks.map((w) => {
          const total = w.plannedHours + w.unplannedHours
          return (
            <li key={w.weekOf} className="flex items-center gap-2 text-2xs">
              <span className="w-20 shrink-0 text-fg-muted">Wk of {formatDate(w.weekOf)}</span>
              <span className="flex h-3 flex-1 gap-0.5" role="img" aria-label={`${hours(w.plannedHours)} planned, ${hours(w.unplannedHours)} unplanned`}>
                {LOAD_SERIES.map((s) =>
                  w[s.key] > 0 ? (
                    <span key={s.key} className="h-full first:rounded-l-sm last:rounded-r-sm" style={{ width: `${(w[s.key] / max) * 100}%`, background: s.color }} />
                  ) : null,
                )}
              </span>
              <span className="w-28 shrink-0 text-right tabular-nums text-fg">
                {hours(total)}
                {total > 0 && <span className="text-fg-muted"> · {percent(w.unplannedHours / total)} unpl.</span>}
              </span>
            </li>
          )
        })}
      </ul>
    </>
  )
}

function AddLearningTask() {
  const create = useCreateTask()
  const [title, setTitle] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    create.mutate({ title: title.trim(), category: 'learning', priority: 'low', planned: true }, { onSuccess: () => setTitle('') })
  }
  return (
    <form onSubmit={submit} className="mt-3 flex gap-2 border-t border-border pt-3">
      <TextInput value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Add something to learn, e.g. IEC 61851-23 Annex CC" aria-label="New learning item" />
      <Button type="submit" disabled={!title.trim() || create.isPending}>
        <Plus className="size-3.5" aria-hidden />
        Add
      </Button>
    </form>
  )
}

export default function LearningPage() {
  const { data, isPending } = useLearning()

  return (
    <>
      <PageHeader title="Learning & Improvement" meta="Where repeated work and missing knowledge are costing time, and what to learn next" />
      {isPending || !data ? (
        <div className="grid gap-3 xl:grid-cols-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-48 animate-pulse rounded-md bg-surface-2" />
          ))}
        </div>
      ) : (
        <div className="grid gap-3 xl:grid-cols-2">
          <Panel title="Knowledge Gaps" info="Closed issues with no knowledge entry. The next person to hit them starts from zero.">
            {data.knowledgeGaps.length === 0 ? (
              <EmptyState message="Every closed issue has a knowledge entry." icon={BookOpen} />
            ) : (
              <ul className="divide-y divide-border">
                {data.knowledgeGaps.map((i) => (
                  <li key={i.id} className="flex items-start gap-2 py-2">
                    <Link to={`/issues/${i.id}`} className="w-16 shrink-0 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                      {i.key}
                    </Link>
                    <span className="min-w-0 flex-1">
                      <span className="block text-xs text-fg">{i.title}</span>
                      <span className="block truncate text-2xs text-fg-subtle">{i.rootCause ? `Root cause: ${i.rootCause}` : 'No root cause recorded'}</span>
                    </span>
                    <Link to="/knowledge?new=1" className="shrink-0 text-2xs font-medium text-accent-strong hover:underline">
                      Write up
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Recurring Problem Areas" info="Tags shared by two or more issues. Candidates for a troubleshooting guide or a design fix.">
            {data.recurring.length === 0 ? (
              <EmptyState message="No repeated topics." icon={Repeat} />
            ) : (
              <ul className="space-y-2.5">
                {data.recurring.map((r) => (
                  <li key={r.tag}>
                    <p className="flex items-center gap-2 text-xs">
                      <Link to={`/issues?q=${encodeURIComponent(r.tag)}&closed=1`} className="font-semibold text-fg hover:text-accent-strong hover:underline">
                        #{r.tag}
                      </Link>
                      <Badge tone="major">{r.issues.length} issues</Badge>
                    </p>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      {r.issues.map((i) => (
                        <Link key={i.id} to={`/issues/${i.id}`} title={i.title} className="inline-flex items-center gap-1 rounded-sm border border-border px-1.5 py-0.5 text-2xs hover:border-accent">
                          <span className="font-mono font-semibold text-accent-strong">{i.key}</span>
                          <SpecBadge spec={ISSUE_STATUS[i.status]} />
                        </Link>
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Automation Candidates" info="Regression or critical cases still run by hand, most valuable first">
            {data.automationCandidates.length === 0 ? (
              <EmptyState message="All regression and critical cases are automated." icon={Bot} />
            ) : (
              <ul className="divide-y divide-border">
                {data.automationCandidates.map(({ testCase, latestResult, manualRuns }) => (
                  <li key={testCase.id} className="flex items-center gap-2 py-1.5 text-xs">
                    <Link to={`/validation/${testCase.id}`} className="w-12 shrink-0 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                      {testCase.key}
                    </Link>
                    <span className="min-w-0 flex-1 truncate text-fg">{testCase.title}</span>
                    {testCase.regression && <Repeat className="size-3 shrink-0 text-fg-subtle" aria-label="Regression" />}
                    <span className="shrink-0 text-2xs text-fg-muted">{PRIORITY[testCase.priority].label}</span>
                    <span className="w-16 shrink-0 text-right text-2xs text-fg-subtle">{manualRuns} manual</span>
                    <SpecBadge spec={EXECUTION_RESULT[latestResult]} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Interruption Trend" info="Planned vs unplanned hours logged per week, last 4 weeks">
            <InterruptionTrend weeks={data.weeklyLoad} />
          </Panel>

          <Panel title="Learning Queue" info="Open tasks in the Learning category">
            {data.learningTasks.length === 0 ? (
              <EmptyState message="Nothing queued." icon={GraduationCap} />
            ) : (
              <ul className="divide-y divide-border">
                {data.learningTasks.map((t) => {
                  const due = t.dueDate ? dueLabel(t.dueDate) : null
                  return (
                    <li key={t.id} className="flex items-center gap-2 py-1.5 text-xs">
                      <Link to={`/tasks/${t.id}`} className="w-16 shrink-0 font-mono text-2xs font-semibold text-accent-strong hover:underline">
                        {t.key}
                      </Link>
                      <span className="min-w-0 flex-1 truncate text-fg">{t.title}</span>
                      {due && <span className={cn('shrink-0 text-2xs', dueTone[due.state])}>{due.text}</span>}
                      <SpecBadge spec={TASK_STATUS[t.status]} />
                    </li>
                  )
                })}
              </ul>
            )}
            <AddLearningTask />
          </Panel>

          <Panel title="Recent Lessons & RCAs" actions={<Link to="/knowledge?type=lesson" className="text-2xs font-medium text-accent-strong hover:underline">All lessons</Link>}>
            {data.lessons.length === 0 ? (
              <EmptyState message="No lessons recorded yet." icon={BookOpen} />
            ) : (
              <ul className="divide-y divide-border">
                {data.lessons.map((k) => (
                  <li key={k.id} className="py-1.5">
                    <Link to={`/knowledge/${k.id}`} className="flex items-center gap-2 text-xs hover:text-accent-strong">
                      <span className="w-14 shrink-0 font-mono text-2xs font-semibold text-accent-strong">{k.key}</span>
                      <SpecBadge spec={KNOWLEDGE_TYPE[k.type]} />
                      <span className="min-w-0 flex-1 truncate text-fg">{k.title}</span>
                      <span className="shrink-0 text-2xs text-fg-subtle">{relativeTime(k.updatedAt)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </>
  )
}
