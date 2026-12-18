import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { Bot, ChevronDown, ChevronRight, FileSignature, Flag, Pencil, Play, Plus, Repeat, Trash2 } from 'lucide-react'
import type { TestCase, TestSuite } from '@/types'
import type { PlanDetail as PlanDetailData } from '@/services'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { StatTile } from '@/components/ui/StatTile'
import { EmptyState } from '@/components/ui/EmptyState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { EXECUTION_RESULT, ISSUE_STATUS, PLAN_STATUS, PRIORITY, SEVERITY } from '@/components/ui/badges'
import { dueLabel, formatDate, percent, relativeTime } from '@/lib/format'
import { dueTone } from '@/features/tasks/due'
import { usePlanDetail, useValidationMutations } from './hooks'
import { CaseDialog, PlanDialog, SuiteDialog } from './ValidationForms'
import { DeleteRecordDialog } from './DeleteRecordDialog'
import { ExcelActions } from './ExcelActions'
import { PlanQuestions } from './PlanQuestions'
import { ResultBar } from './ResultBar'
import { RecordExecutionDialog } from './RecordExecutionDialog'
import { SignOffDialog } from './SignOffDialog'

/** Above this size a plan opens with its suites folded, so the page stays usable. */
const FOLD_SUITES_ABOVE_CASES = 50

export function CaseFlags({ testCase }: { testCase: TestCase }) {
  return (
    <span className="inline-flex items-center gap-1 text-fg-subtle">
      {testCase.regression && <Repeat className="size-3" aria-label="Regression" />}
      {testCase.automated && <Bot className="size-3" aria-label="Automated" />}
      {(testCase.parameterToConfirm || testCase.notesToConfirm) && <Flag className="size-3 text-warning-ink" aria-label="Value to confirm" />}
    </span>
  )
}

function PlanBody({ detail }: { detail: PlanDetailData }) {
  const navigate = useNavigate()
  const { summary, suites, regression, openIssues } = detail
  const { plan } = summary
  const [recording, setRecording] = useState<TestCase | null>(null)
  const [signing, setSigning] = useState(false)
  const [addingSuite, setAddingSuite] = useState(false)
  const [addingCase, setAddingCase] = useState<{ id: string; name: string } | null>(null)
  const [editingPlan, setEditingPlan] = useState(false)
  const [deletingPlan, setDeletingPlan] = useState(false)
  const [editingSuite, setEditingSuite] = useState<TestSuite | null>(null)
  const [deletingSuite, setDeletingSuite] = useState<TestSuite | null>(null)
  const [editingCase, setEditingCase] = useState<{ testCase: TestCase; suite: TestSuite } | null>(null)
  const [deletingCase, setDeletingCase] = useState<TestCase | null>(null)
  const [folded, setFolded] = useState(() => new Set(summary.totalCases > FOLD_SUITES_ABOVE_CASES ? suites.map((s) => s.suite.id) : []))
  const toggleFold = (id: string) =>
    setFolded((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })
  const { setPlanStatus } = useValidationMutations()
  const editable = plan.status === 'draft' || plan.status === 'active'
  const due = plan.status === 'active' ? dueLabel(plan.dueDate) : null

  return (
    <>
      <nav className="mb-2 flex items-center gap-1 text-2xs text-fg-subtle" aria-label="Breadcrumb">
        <Link to="/validation" className="hover:text-accent-strong hover:underline">
          Validation
        </Link>
        <ChevronRight className="size-3" aria-hidden />
        <span className="font-medium text-fg-muted">{plan.key}</span>
      </nav>

      <header className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold leading-tight tracking-tight text-fg">
            <span className="mr-2 font-mono text-accent-strong">{plan.key}</span>
            {plan.name}
          </h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-2xs text-fg-muted">
            <SpecBadge spec={PLAN_STATUS[plan.status]} />
            <span>
              Target FW <span className="font-mono font-semibold text-fg">{plan.targetFirmware}</span>
            </span>
            <span>
              {formatDate(plan.startDate)} → {formatDate(plan.dueDate)}
            </span>
            {due && <span className={dueTone[due.state]}>{due.text}</span>}
            {plan.signedOffAt && (
              <span className="text-success-ink">
                Signed off by {plan.signedOffBy} {relativeTime(plan.signedOffAt)}
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <ExcelActions planId={plan.id} canImport={editable} />
          {editable && (
            <Button size="sm" onClick={() => setEditingPlan(true)}>
              <Pencil className="size-3.5" aria-hidden />
              Edit
            </Button>
          )}
          <Button size="sm" onClick={() => setDeletingPlan(true)}>
            <Trash2 className="size-3.5" aria-hidden />
            Delete
          </Button>
          {plan.status !== 'signed_off' && plan.status !== 'archived' && (
            <Button size="sm" onClick={() => setAddingSuite(true)}>
              <Plus className="size-3.5" aria-hidden />
              Add suite
            </Button>
          )}
          {plan.status === 'draft' && (
            <Button variant="primary" size="sm" disabled={setPlanStatus.isPending} onClick={() => setPlanStatus.mutate({ planId: plan.id, to: 'active' })}>
              <Play className="size-3.5" aria-hidden />
              Activate plan
            </Button>
          )}
          {plan.status === 'active' && summary.totalCases > 0 && (
            <Button variant="primary" size="sm" onClick={() => setSigning(true)}>
              <FileSignature className="size-3.5" aria-hidden />
              Release sign-off
            </Button>
          )}
        </div>
      </header>
      {addingSuite && <SuiteDialog planId={plan.id} onClose={() => setAddingSuite(false)} />}
      {addingCase && <CaseDialog suiteId={addingCase.id} suiteName={addingCase.name} onClose={() => setAddingCase(null)} />}
      {editingPlan && <PlanDialog plan={plan} onClose={() => setEditingPlan(false)} />}
      {deletingPlan && (
        <DeleteRecordDialog
          target={{ type: 'test_plan', id: plan.id }}
          recordKey={plan.key}
          title={plan.name}
          onClose={() => setDeletingPlan(false)}
          onDeleted={() => navigate('/validation', { replace: true })}
        />
      )}
      {editingSuite && <SuiteDialog planId={plan.id} suite={editingSuite} onClose={() => setEditingSuite(null)} />}
      {deletingSuite && <DeleteRecordDialog target={{ type: 'test_suite', id: deletingSuite.id }} recordKey={deletingSuite.key} title={deletingSuite.name} onClose={() => setDeletingSuite(null)} />}
      {editingCase && <CaseDialog suiteId={editingCase.suite.id} suiteName={editingCase.suite.name} testCase={editingCase.testCase} onClose={() => setEditingCase(null)} />}
      {deletingCase && <DeleteRecordDialog target={{ type: 'test_case', id: deletingCase.id }} recordKey={deletingCase.key} title={deletingCase.title} onClose={() => setDeletingCase(null)} />}
      {suites.length === 0 && (
        <Panel className="mb-3">
          <EmptyState message="This plan has no suites yet. Add a suite, then add test cases to it." icon={Plus} />
        </Panel>
      )}

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Release Summary" info="Latest result per test case in this plan">
            <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
              <StatTile label="Pass rate" value={percent(summary.passRate)} tone="accent" />
              <StatTile label="Executed" value={percent(summary.progress)} tone="neutral" />
              <StatTile label="Pass" value={summary.counts.pass} tone="success" />
              <StatTile label="Fail" value={summary.counts.fail} tone="danger" />
              <StatTile label="Blocked" value={summary.counts.blocked} tone="major" />
              <StatTile label="Regression" value={`${regression.passed}/${regression.total}`} tone="info" />
            </div>
            <ResultBar counts={summary.counts} className="mt-3" />

            <h3 className="mb-1 mt-4 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">Open issues from this plan (release risk)</h3>
            {openIssues.length === 0 ? (
              <p className="text-xs text-fg-subtle">None.</p>
            ) : (
              <ul className="divide-y divide-border rounded-md border border-border">
                {openIssues.map((i) => (
                  <li key={i.id}>
                    <Link to={`/issues/${i.id}`} className="flex items-center gap-2 px-2.5 py-1.5 text-xs hover:bg-surface-2">
                      <span className="w-16 shrink-0 font-mono text-2xs font-semibold text-accent-strong">{i.key}</span>
                      <span className="min-w-0 flex-1 truncate text-fg">{i.title}</span>
                      <SpecBadge spec={SEVERITY[i.severity]} />
                      <SpecBadge spec={ISSUE_STATUS[i.status]} />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          {suites.length > 1 && (
            <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs">
              <span className="text-fg-muted">
                {suites.length} suites · {summary.totalCases} cases
              </span>
              <span className="flex items-center gap-3">
                <Link to={`/validation?tab=cases&plan=${plan.id}`} className="font-medium text-accent-strong hover:underline">
                  Search and filter cases
                </Link>
                <button type="button" onClick={() => setFolded(new Set())} className="font-medium text-accent-strong hover:underline">
                  Expand all
                </button>
                <button type="button" onClick={() => setFolded(new Set(suites.map((s) => s.suite.id)))} className="font-medium text-accent-strong hover:underline">
                  Collapse all
                </button>
              </span>
            </div>
          )}

          {suites.map(({ suite, rows }) => {
            const counts = { pass: 0, fail: 0, blocked: 0, not_executed: 0 }
            for (const r of rows) counts[r.latest?.result ?? 'not_executed'] += 1
            const isFolded = folded.has(suite.id)
            return (
              <Panel
                key={suite.id}
                title={`${suite.key} · ${suite.name} (${rows.length})`}
                info={[suite.description, suite.standard].filter(Boolean).join(' · ')}
                actions={
                  <>
                    {rows.length > 0 && <ResultBar counts={counts} showLegend={false} className="w-32" />}
                    <Button size="sm" variant="ghost" className="px-1.5" title={isFolded ? 'Show cases' : 'Hide cases'} aria-expanded={!isFolded} aria-label={`${isFolded ? 'Show' : 'Hide'} cases in ${suite.key}`} onClick={() => toggleFold(suite.id)}>
                      {isFolded ? <ChevronRight className="size-3.5" aria-hidden /> : <ChevronDown className="size-3.5" aria-hidden />}
                    </Button>
                    {editable && (
                      <>
                        <Button size="sm" variant="ghost" onClick={() => setAddingCase({ id: suite.id, name: suite.name })}>
                          <Plus className="size-3.5" aria-hidden />
                          Add case
                        </Button>
                        <Button size="sm" variant="ghost" className="px-1.5" title="Edit suite" aria-label={`Edit suite ${suite.key}`} onClick={() => setEditingSuite(suite)}>
                          <Pencil className="size-3.5" aria-hidden />
                        </Button>
                        <Button size="sm" variant="ghost" className="px-1.5" title="Delete suite" aria-label={`Delete suite ${suite.key}`} onClick={() => setDeletingSuite(suite)}>
                          <Trash2 className="size-3.5" aria-hidden />
                        </Button>
                      </>
                    )}
                  </>
                }
                bodyClassName={isFolded ? 'p-0 pb-1' : 'p-0'}
              >
                {!isFolded && <div className="overflow-x-auto">
                  <table className="w-full min-w-[760px] table-fixed text-left text-xs">
                    <thead>
                      <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
                        <th className="w-20 py-1.5 pl-3 font-medium">Case</th>
                        <th className="py-1.5 font-medium">Title</th>
                        <th className="w-24 py-1.5 font-medium">Priority</th>
                        <th className="w-24 py-1.5 font-medium">Latest</th>
                        <th className="w-40 py-1.5 font-medium">Config</th>
                        <th className="w-20 py-1.5 font-medium">Issue</th>
                        <th className="w-36 py-1.5 pr-3 text-right font-medium" />
                      </tr>
                    </thead>
                    <tbody>
                      {rows.length === 0 && (
                        <tr>
                          <td colSpan={7} className="px-3 py-4 text-center text-xs text-fg-subtle">
                            No test cases in this suite yet.
                          </td>
                        </tr>
                      )}
                      {rows.map(({ testCase, latest }) => (
                        <tr key={testCase.id} onClick={() => navigate(`/validation/${testCase.id}`)} className="cursor-pointer border-b border-border last:border-b-0 hover:bg-surface-2">
                          <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                            <Link to={`/validation/${testCase.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                              {testCase.key}
                            </Link>
                          </td>
                          <td className="py-2 pr-2">
                            <span className="flex items-center gap-1.5">
                              <span className="truncate font-medium text-fg">{testCase.title}</span>
                              <CaseFlags testCase={testCase} />
                            </span>
                            {latest?.notes && <span className="block truncate text-2xs text-fg-subtle">{latest.notes}</span>}
                          </td>
                          <td className="py-2 text-2xs text-fg-muted">{PRIORITY[testCase.priority].label}</td>
                          <td className="py-2">
                            <SpecBadge spec={EXECUTION_RESULT[latest?.result ?? 'not_executed']} />
                          </td>
                          <td className="truncate py-2 text-2xs text-fg-muted">
                            {latest?.executedAt ? (
                              <>
                                <span className="font-mono text-fg">FW {latest.firmwareVersion}</span> · {latest.hwRevision}
                                <span className="block">{relativeTime(latest.executedAt)}</span>
                              </>
                            ) : (
                              '—'
                            )}
                          </td>
                          <td className="py-2">
                            {latest?.issueId ? (
                              <Link to={`/issues/${latest.issueId}`} onClick={(e) => e.stopPropagation()} className="font-mono text-2xs font-semibold text-danger-ink hover:underline">
                                Issue
                              </Link>
                            ) : (
                              <span className="text-fg-subtle">—</span>
                            )}
                          </td>
                          <td className="py-2 pr-3" onClick={(e) => e.stopPropagation()}>
                            <span className="flex items-center justify-end gap-0.5">
                              {plan.status === 'active' && (
                                <Button size="sm" className="mr-1" onClick={() => setRecording(testCase)}>
                                  Record
                                </Button>
                              )}
                              {editable && (
                                <>
                                  <Button size="sm" variant="ghost" className="px-1.5" title="Edit case" aria-label={`Edit ${testCase.key}`} onClick={() => setEditingCase({ testCase, suite })}>
                                    <Pencil className="size-3.5" aria-hidden />
                                  </Button>
                                  <Button size="sm" variant="ghost" className="px-1.5" title="Delete case" aria-label={`Delete ${testCase.key}`} onClick={() => setDeletingCase(testCase)}>
                                    <Trash2 className="size-3.5" aria-hidden />
                                  </Button>
                                </>
                              )}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>}
              </Panel>
            )
          })}
        </div>

        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <dt className="text-2xs text-fg-subtle">Product</dt>
                <dd className="font-medium text-fg">{plan.product}</dd>
              </div>
              <div>
                <dt className="text-2xs text-fg-subtle">Release</dt>
                <dd className="font-medium text-fg">{plan.release}</dd>
              </div>
              <div>
                <dt className="text-2xs text-fg-subtle">Suites</dt>
                <dd className="font-medium text-fg">{suites.length}</dd>
              </div>
              <div>
                <dt className="text-2xs text-fg-subtle">Cases</dt>
                <dd className="font-medium text-fg">{summary.totalCases}</dd>
              </div>
            </dl>
            <p className="mt-3 flex items-center gap-3 text-2xs text-fg-subtle">
              <span className="flex items-center gap-1">
                <Repeat className="size-3" aria-hidden /> regression
              </span>
              <span className="flex items-center gap-1">
                <Bot className="size-3" aria-hidden /> automated
              </span>
              <span className="flex items-center gap-1">
                <Flag className="size-3 text-warning-ink" aria-hidden /> value to confirm
              </span>
            </p>
          </Panel>
          <PlanQuestions plan={plan} editable={editable} />
          <LinkedRecords refs={plan.links} owner={{ type: 'test_plan', id: plan.id }} />
          <ActivityTimeline entity={{ type: 'test_plan', id: plan.id }} />
        </aside>
      </div>

      {recording && <RecordExecutionDialog testCase={recording} plan={plan} onClose={() => setRecording(null)} />}
      {signing && <SignOffDialog detail={detail} onClose={() => setSigning(false)} />}
    </>
  )
}

export function PlanDetail({ id }: { id: string }) {
  const { data, isPending, isError } = usePlanDetail(id)
  if (isPending) return <div className="h-64 animate-pulse rounded-md bg-surface-2" aria-label="Loading plan" />
  if (isError) return <NotFound what="Test plan" id={id} />
  return <PlanBody detail={data} />
}

export function NotFound({ what, id }: { what: string; id: string }) {
  return (
    <Panel>
      <EmptyState message={`${what} "${id}" was not found.`} />
      <p className="text-center">
        <Link to="/validation" className="text-xs font-medium text-accent-strong hover:underline">
          Back to Validation
        </Link>
      </p>
    </Panel>
  )
}
