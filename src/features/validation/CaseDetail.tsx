import { useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'
import { Bot, ChevronRight, ClipboardCheck, Flag, Pencil, Repeat, Trash2 } from 'lucide-react'
import type { CaseDetail as CaseDetailData } from '@/services'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { EmptyState } from '@/components/ui/EmptyState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { AUTOMATION_STATUS, EXECUTION_RESULT, PRIORITY, TEST_TYPE } from '@/components/ui/badges'
import { formatDateTime, relativeTime } from '@/lib/format'
import { useCaseDetail } from './hooks'
import { NotFound } from './PlanDetail'
import { RecordExecutionDialog } from './RecordExecutionDialog'
import { CaseDialog } from './ValidationForms'
import { DeleteRecordDialog } from './DeleteRecordDialog'

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">{title}</h3>
      {children}
    </section>
  )
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-2xs text-fg-subtle">{label}</dt>
      <dd className="font-medium text-fg">{children}</dd>
    </div>
  )
}

function CaseBody({ detail }: { detail: CaseDetailData }) {
  const { testCase, suite, plan, executions } = detail
  const navigate = useNavigate()
  const [recording, setRecording] = useState(false)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const runs = executions.filter((e) => e.executedAt)
  const editable = plan.status === 'draft' || plan.status === 'active'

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
        <span>{suite.key}</span>
        <ChevronRight className="size-3" aria-hidden />
        <span className="font-medium text-fg-muted">{testCase.key}</span>
      </nav>

      <header className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
            <span className="mr-2 font-mono text-accent-strong">{testCase.key}</span>
            {testCase.title}
          </h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <SpecBadge spec={EXECUTION_RESULT[runs[0]?.result ?? 'not_executed']} />
            <SpecBadge spec={PRIORITY[testCase.priority]} />
            {testCase.testType && <SpecBadge spec={TEST_TYPE[testCase.testType]} />}
            {(testCase.parameterToConfirm || testCase.notesToConfirm) && (
              <Badge tone="warning">
                <Flag className="mr-1 size-3" aria-hidden />
                To confirm
              </Badge>
            )}
            {testCase.regression && (
              <Badge tone="info">
                <Repeat className="mr-1 size-3" aria-hidden />
                Regression
              </Badge>
            )}
            {testCase.automated && (
              <Badge tone="success">
                <Bot className="mr-1 size-3" aria-hidden />
                Automated
              </Badge>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {editable && (
            <>
              <Button size="sm" onClick={() => setEditing(true)}>
                <Pencil className="size-3.5" aria-hidden />
                Edit
              </Button>
              <Button size="sm" onClick={() => setDeleting(true)}>
                <Trash2 className="size-3.5" aria-hidden />
                Delete
              </Button>
            </>
          )}
          {plan.status === 'active' && (
            <Button variant="primary" size="sm" onClick={() => setRecording(true)}>
              <ClipboardCheck className="size-3.5" aria-hidden />
              Record result
            </Button>
          )}
        </div>
      </header>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Test Definition">
            <div className="space-y-3">
              <Section title="Objective">
                <p className="text-xs text-fg">{testCase.objective}</p>
              </Section>
              <Section title="Preconditions">
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-fg">
                  {testCase.preconditions.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </Section>
              <Section title="Steps">
                <ol className="list-decimal space-y-0.5 pl-5 text-xs text-fg">
                  {testCase.steps.map((s, i) => (
                    <li key={i}>{s}</li>
                  ))}
                </ol>
              </Section>
              <div className="rounded-md border border-success/30 bg-success-soft/50 p-2.5">
                <p className="text-2xs font-semibold uppercase tracking-wider text-success-ink">Expected</p>
                <p className="mt-0.5 text-xs text-fg">{testCase.expected}</p>
              </div>
              {testCase.notes && (
                <Section title="Notes / assumptions">
                  <p className={testCase.notesToConfirm ? 'inline-block rounded-sm bg-warning-soft px-1.5 py-0.5 text-xs text-fg' : 'text-xs text-fg'}>{testCase.notes}</p>
                </Section>
              )}
            </div>
          </Panel>

          <Panel title="Execution History" info="Every run of this case, newest first, with the firmware and hardware it ran on" bodyClassName="p-0">
            {runs.length === 0 ? (
              <div className="p-3">
                <EmptyState message="Not executed yet." icon={ClipboardCheck} />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[680px] text-left text-xs">
                  <thead>
                    <tr className="border-y border-border bg-surface-2 text-2xs text-fg-muted">
                      <th className="py-1.5 pl-3 font-medium">Run</th>
                      <th className="py-1.5 font-medium">Result</th>
                      <th className="py-1.5 font-medium">Firmware · HW</th>
                      <th className="py-1.5 font-medium">Issue</th>
                      <th className="py-1.5 font-medium">Notes</th>
                      <th className="py-1.5 pr-3 text-right font-medium">When</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((e) => (
                      <tr key={e.id} className="border-b border-border last:border-b-0">
                        <td className="py-2 pl-3">
                          <Link to={`/validation/${e.id}`} className="font-mono text-2xs font-semibold text-accent-strong hover:underline">
                            {e.key}
                          </Link>
                          {e.retestOfIssueId && <span className="block text-2xs text-fg-subtle">retest</span>}
                        </td>
                        <td className="py-2">
                          <SpecBadge spec={EXECUTION_RESULT[e.result]} />
                        </td>
                        <td className="py-2 text-2xs text-fg-muted">
                          <span className="font-mono text-fg">{e.firmwareVersion}</span> · {e.chargerModel} {e.hwRevision}
                        </td>
                        <td className="py-2">
                          {e.issueId ? (
                            <Link to={`/issues/${e.issueId}`} className="text-2xs font-semibold text-danger-ink hover:underline">
                              View issue
                            </Link>
                          ) : (
                            <span className="text-fg-subtle">—</span>
                          )}
                        </td>
                        <td className="max-w-64 truncate py-2 text-2xs text-fg-muted" title={e.notes}>
                          {e.notes ?? '—'}
                        </td>
                        <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle" title={e.executedAt && formatDateTime(e.executedAt)}>
                          {e.executedAt && relativeTime(e.executedAt)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>

        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <dt className="text-2xs text-fg-subtle">Plan</dt>
                <dd className="font-medium text-fg">
                  <Link to={`/validation/${plan.id}`} className="text-accent-strong hover:underline">
                    {plan.key}
                  </Link>{' '}
                  {plan.release}
                </dd>
              </div>
              <div>
                <dt className="text-2xs text-fg-subtle">Suite</dt>
                <dd className="font-medium text-fg">{suite.name}</dd>
              </div>
              <div>
                <dt className="text-2xs text-fg-subtle">Runs</dt>
                <dd className="font-medium text-fg">{runs.length}</dd>
              </div>
              {testCase.testParameter && (
                <Detail label="Test parameter">
                  {testCase.testParameter}
                  {testCase.parameterValue && (
                    <>
                      {' = '}
                      <span className={testCase.parameterToConfirm ? 'rounded-sm bg-warning-soft px-1' : undefined} title={testCase.parameterToConfirm ? 'Take the limit from the product spec or standard' : undefined}>
                        {testCase.parameterValue}
                      </span>
                    </>
                  )}
                </Detail>
              )}
              {testCase.testInterface && <Detail label="Interface">{testCase.testInterface}</Detail>}
              {testCase.testEquipment && <Detail label="Equipment">{testCase.testEquipment}</Detail>}
              {testCase.standard && <Detail label="Standard / reference">{testCase.standard}</Detail>}
              {testCase.automationStatus && <Detail label="Automation status">{AUTOMATION_STATUS[testCase.automationStatus].label}</Detail>}
              {testCase.source && <Detail label="Source">{testCase.source}</Detail>}
              {testCase.automationScriptId && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Automation</dt>
                  <dd>
                    <Link to={`/automation/${testCase.automationScriptId}`} className="font-medium text-accent-strong hover:underline">
                      View script
                    </Link>
                  </dd>
                </div>
              )}
            </dl>
          </Panel>
          <LinkedRecords refs={testCase.links} owner={{ type: 'test_case', id: testCase.id }} />
          <ActivityTimeline entity={{ type: 'test_case', id: testCase.id }} />
        </aside>
      </div>

      {recording && <RecordExecutionDialog testCase={testCase} plan={plan} onClose={() => setRecording(false)} />}
      {editing && <CaseDialog suiteId={suite.id} suiteName={suite.name} testCase={testCase} onClose={() => setEditing(false)} />}
      {deleting && (
        <DeleteRecordDialog
          target={{ type: 'test_case', id: testCase.id }}
          recordKey={testCase.key}
          title={testCase.title}
          onClose={() => setDeleting(false)}
          onDeleted={() => navigate(`/validation/${plan.id}`, { replace: true })}
        />
      )}
    </>
  )
}

export function CaseDetail({ id }: { id: string }) {
  const { data, isPending, isError } = useCaseDetail(id)
  if (isPending) return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label="Loading test case" />
  if (isError) return <NotFound what="Test case" id={id} />
  return <CaseBody detail={data} />
}
