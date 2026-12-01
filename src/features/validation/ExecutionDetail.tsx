import { Link } from 'react-router'
import { ChevronRight } from 'lucide-react'
import { Panel } from '@/components/ui/Panel'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { EXECUTION_RESULT } from '@/components/ui/badges'
import { formatDateTime } from '@/lib/format'
import { useExecution } from './hooks'
import { NotFound } from './PlanDetail'

/** One run: result, the exact firmware + hardware it ran on, and what it raised or retested. */
export function ExecutionDetail({ id }: { id: string }) {
  const { data, isPending, isError } = useExecution(id)
  if (isPending) return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label="Loading execution" />
  if (isError) return <NotFound what="Execution" id={id} />
  const { execution: e, testCase, plan } = data

  const facts: [string, string][] = [
    ['Product', e.product],
    ['Charger model', e.chargerModel],
    ['HW revision', e.hwRevision],
    ['Firmware', e.firmwareVersion],
    ['Executed by', e.executedBy],
    ['Executed', e.executedAt ? formatDateTime(e.executedAt) : 'Not executed'],
  ]

  return (
    <>
      <nav className="mb-2 flex flex-wrap items-center gap-1 text-2xs text-fg-subtle" aria-label="Breadcrumb">
        <Link to="/validation" className="hover:text-accent-strong hover:underline">
          Validation
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <Link to={`/validation/${plan.id}`} className="hover:text-accent-strong hover:underline">
          {plan.key}
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <Link to={`/validation/${testCase.id}`} className="hover:text-accent-strong hover:underline">
          {testCase.key}
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <span className="font-medium text-fg-muted">{e.key}</span>
      </nav>

      <header className="mb-3">
        <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
          <span className="mr-2 font-mono text-accent-strong">{e.key}</span>
          {testCase.key} {testCase.title}
        </h1>
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <SpecBadge spec={EXECUTION_RESULT[e.result]} />
          {e.retestOfIssueId && (
            <Link to={`/issues/${e.retestOfIssueId}`} className="text-2xs font-medium text-accent-strong hover:underline">
              Retest of issue
            </Link>
          )}
          {e.issueId && (
            <Link to={`/issues/${e.issueId}`} className="text-2xs font-semibold text-danger-ink hover:underline">
              Raised issue
            </Link>
          )}
        </div>
      </header>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Configuration">
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {facts.map(([label, value]) => (
                <div key={label}>
                  <dt className="text-2xs text-fg-subtle">{label}</dt>
                  <dd className="text-xs font-medium text-fg">{value}</dd>
                </div>
              ))}
            </dl>
          </Panel>
          <Panel title="Notes">
            <p className="text-xs text-fg">{e.notes ?? <span className="text-fg-subtle">No notes.</span>}</p>
          </Panel>
          <Panel title="Expected">
            <p className="text-xs text-fg">{testCase.expected}</p>
          </Panel>
        </div>
        <aside className="space-y-3">
          <LinkedRecords refs={e.links} owner={{ type: 'test_execution', id: e.id }} />
          <ActivityTimeline entity={{ type: 'test_execution', id: e.id }} />
        </aside>
      </div>
    </>
  )
}
