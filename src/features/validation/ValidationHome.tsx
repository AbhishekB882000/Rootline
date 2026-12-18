import { useCallback, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { FilterX, Plus } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { PlanDialog } from './ValidationForms'
import { ExcelActions } from './ExcelActions'
import type { ExecutionResult, TestType } from '@/types'
import type { PlanSummary } from '@/services'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Segmented } from '@/components/ui/Segmented'
import { SearchInput } from '@/components/ui/SearchInput'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { Pagination } from '@/components/ui/Pagination'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { EXECUTION_RESULT, PLAN_STATUS, PRIORITY, TEST_TYPE, optionsFrom } from '@/components/ui/badges'
import { dueLabel, formatDate, percent, relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { dueTone } from '@/features/tasks/due'
import { useCaseLibrary, useExecutionLog, usePlanSummaries, useSuites } from './hooks'
import { ResultBar } from './ResultBar'
import { CaseFlags } from './PlanDetail'

type Tab = 'plans' | 'cases' | 'executions'
const PAGE_SIZE = 25

/** Tab + filter state in the URL, like the other list pages. */
function useValidationParams() {
  const [params, setParams] = useSearchParams()
  const tab: Tab = params.get('tab') === 'cases' || params.get('tab') === 'executions' ? (params.get('tab') as Tab) : 'plans'
  const state = {
    tab,
    search: params.get('q') ?? '',
    planId: params.get('plan') ?? '',
    suiteId: params.get('suite') ?? '',
    testTypes: (params.get('type')?.split(',').filter(Boolean) ?? []) as TestType[],
    results: (params.get('result')?.split(',').filter(Boolean) ?? []) as ExecutionResult[],
    regressionOnly: params.get('regression') === '1',
    toConfirmOnly: params.get('confirm') === '1',
    page: Math.max(1, Number(params.get('page')) || 1),
  }
  const update = useCallback(
    (patch: Partial<Record<'tab' | 'q' | 'plan' | 'suite' | 'type' | 'result' | 'regression' | 'confirm' | 'page', string>>) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(patch.tab !== undefined ? '' : prev)
          for (const [k, v] of Object.entries(patch)) {
            if (v) next.set(k, v)
            else next.delete(k)
          }
          if (patch.page === undefined) next.delete('page')
          if (next.get('tab') === 'plans') next.delete('tab')
          return next
        },
        { replace: true },
      ),
    [setParams],
  )
  return { state, update }
}

function PlanCard({ s }: { s: PlanSummary }) {
  const { plan } = s
  const due = plan.status === 'active' ? dueLabel(plan.dueDate) : null
  return (
    <Link to={`/validation/${plan.id}`} className="block rounded-md border border-border bg-surface p-3 shadow-card transition-colors hover:border-accent">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-mono text-2xs font-semibold text-accent-strong">{plan.key}</p>
          <p className="truncate text-sm font-semibold text-fg">{plan.release}</p>
          <p className="truncate text-2xs text-fg-muted">{plan.name}</p>
        </div>
        <SpecBadge spec={PLAN_STATUS[plan.status]} />
      </div>
      <div className="mt-3 flex items-end justify-between">
        <div>
          <span className="text-2xl font-bold tabular-nums text-fg">{percent(s.passRate)}</span>
          <span className="ml-1 text-2xs text-fg-muted">pass · {percent(s.progress)} executed</span>
        </div>
        <span className={cn('text-2xs', due ? dueTone[due.state] : 'text-fg-subtle')}>{due ? due.text : `Due ${formatDate(plan.dueDate)}`}</span>
      </div>
      <ResultBar counts={s.counts} className="mt-2" />
      <p className={cn('mt-2 text-2xs', s.openIssueIds.length ? 'font-medium text-danger-ink' : 'text-fg-subtle')}>
        {s.openIssueIds.length ? `${s.openIssueIds.length} open issue${s.openIssueIds.length > 1 ? 's' : ''} from this plan` : 'No open issues from this plan'}
      </p>
    </Link>
  )
}

function PlansTab() {
  const { data, isPending } = usePlanSummaries()
  if (isPending)
    return (
      <div className="grid gap-3 p-3 lg:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i} className="h-44 animate-pulse rounded-md bg-surface-2" />
        ))}
      </div>
    )
  if (!data?.length)
    return (
      <div className="py-8">
        <EmptyState message="No test plans yet. Create one per release with New Test Plan." icon={FilterX} />
      </div>
    )
  return (
    <div className="grid gap-3 p-3 lg:grid-cols-2 2xl:grid-cols-3">
      {data.map((s) => (
        <PlanCard key={s.plan.id} s={s} />
      ))}
    </div>
  )
}

const RESULT_OPTIONS = optionsFrom(EXECUTION_RESULT)
const TEST_TYPE_OPTIONS = optionsFrom(TEST_TYPE)

function CasesTab({ planOptions }: { planOptions: { value: string; label: string }[] }) {
  const navigate = useNavigate()
  const { state, update } = useValidationParams()
  const { data: suites = [] } = useSuites(state.planId || undefined)
  const { data, isFetching, isPending } = useCaseLibrary({
    search: state.search || undefined,
    planId: state.planId || undefined,
    suiteId: state.suiteId || undefined,
    testType: state.testTypes.length ? state.testTypes : undefined,
    result: state.results.length ? state.results : undefined,
    regressionOnly: state.regressionOnly || undefined,
    toConfirmOnly: state.toConfirmOnly || undefined,
    offset: (state.page - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  })
  const filtered = Boolean(state.search || state.planId || state.suiteId || state.testTypes.length || state.results.length || state.regressionOnly || state.toConfirmOnly)

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 px-3 pt-3">
        <SearchInput value={state.search} onChange={(q) => update({ q })} placeholder="Search case, title, suite, parameter, equipment, standard…" className="w-full sm:w-80" />
        <FilterSelect aria-label="Plan" placeholder="All plans" options={planOptions} value={state.planId} onChange={(e) => update({ plan: e.target.value, suite: '' })} className="w-44" />
        <FilterSelect aria-label="Suite" placeholder="All suites" options={suites.map((s) => ({ value: s.id, label: `${s.key} · ${s.name}` }))} value={state.suiteId} onChange={(e) => update({ suite: e.target.value })} className="w-52" />
        <MultiSelect label="Type" options={TEST_TYPE_OPTIONS} value={state.testTypes} onChange={(t) => update({ type: t.join(',') })} />
        <MultiSelect label="Latest result" options={RESULT_OPTIONS} value={state.results} onChange={(r) => update({ result: r.join(',') })} />
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          <input type="checkbox" checked={state.regressionOnly} onChange={(e) => update({ regression: e.target.checked ? '1' : '' })} className="accent-[var(--accent)]" />
          Regression only
        </label>
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          <input type="checkbox" checked={state.toConfirmOnly} onChange={(e) => update({ confirm: e.target.checked ? '1' : '' })} className="accent-[var(--accent)]" />
          To confirm
        </label>
        {filtered && (
          <button type="button" onClick={() => update({ tab: 'cases' })} className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline">
            <FilterX className="size-3.5" aria-hidden />
            Clear
          </button>
        )}
      </div>
      <div className={cn('mt-2 overflow-x-auto', isFetching && !isPending && 'opacity-70')}>
        <table className="w-full min-w-[820px] text-left text-xs">
          <thead>
            <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
              <th className="w-20 py-2 pl-3 font-medium">Case</th>
              <th className="py-2 font-medium">Title</th>
              <th className="w-44 py-2 font-medium">Plan · Suite</th>
              <th className="w-20 py-2 font-medium">Type</th>
              <th className="w-24 py-2 font-medium">Priority</th>
              <th className="w-24 py-2 font-medium">Latest</th>
              <th className="w-28 py-2 pr-3 text-right font-medium">Last run</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map(({ testCase, suite, plan, latest }) => (
              <tr key={testCase.id} onClick={() => navigate(`/validation/${testCase.id}`)} className="cursor-pointer border-b border-border hover:bg-surface-2">
                <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                  <Link to={`/validation/${testCase.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                    {testCase.key}
                  </Link>
                </td>
                <td className="py-2 pr-2">
                  <span className="flex items-center gap-1.5">
                    <span className="font-medium text-fg">{testCase.title}</span>
                    <CaseFlags testCase={testCase} />
                  </span>
                </td>
                <td className="py-2 text-2xs text-fg-muted">
                  {plan.key} · {suite.key}
                </td>
                <td className="py-2">{testCase.testType ? <SpecBadge spec={TEST_TYPE[testCase.testType]} /> : <span className="text-fg-subtle">—</span>}</td>
                <td className="py-2 text-2xs text-fg-muted">{PRIORITY[testCase.priority].label}</td>
                <td className="py-2">
                  <SpecBadge spec={EXECUTION_RESULT[latest?.result ?? 'not_executed']} />
                </td>
                <td className="py-2 pr-3 text-right text-2xs text-fg-subtle">{latest?.executedAt ? relativeTime(latest.executedAt) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {data?.items.length === 0 && (
          <div className="py-6">
            <EmptyState message="No test cases match these filters." icon={FilterX} />
          </div>
        )}
      </div>
      {data && data.total > 0 && (
        <div className="px-3 pb-2">
          <Pagination page={state.page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(p) => update({ page: String(p) })} />
        </div>
      )}
    </>
  )
}

function ExecutionsTab({ planOptions }: { planOptions: { value: string; label: string }[] }) {
  const navigate = useNavigate()
  const { state, update } = useValidationParams()
  const { data, isFetching, isPending } = useExecutionLog({
    search: state.search || undefined,
    planId: state.planId || undefined,
    result: state.results.length ? state.results : undefined,
    offset: (state.page - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  })

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 px-3 pt-3">
        <SearchInput value={state.search} onChange={(q) => update({ q })} placeholder="Search run, case, firmware, notes…" className="w-full sm:w-72" />
        <FilterSelect aria-label="Plan" placeholder="All plans" options={planOptions} value={state.planId} onChange={(e) => update({ plan: e.target.value })} className="w-44" />
        <MultiSelect label="Result" options={RESULT_OPTIONS.filter((o) => o.value !== 'not_executed')} value={state.results} onChange={(r) => update({ result: r.join(',') })} />
      </div>
      <div className={cn('mt-2 overflow-x-auto', isFetching && !isPending && 'opacity-70')}>
        <table className="w-full min-w-[860px] text-left text-xs">
          <thead>
            <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
              <th className="w-20 py-2 pl-3 font-medium">Run</th>
              <th className="py-2 font-medium">Case</th>
              <th className="w-24 py-2 font-medium">Result</th>
              <th className="w-56 py-2 font-medium">Firmware · HW</th>
              <th className="w-20 py-2 font-medium">Issue</th>
              <th className="w-24 py-2 pr-3 text-right font-medium">When</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map(({ execution: e, testCase }) => (
              <tr key={e.id} onClick={() => navigate(`/validation/${e.id}`)} className="cursor-pointer border-b border-border hover:bg-surface-2">
                <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                  <Link to={`/validation/${e.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                    {e.key}
                  </Link>
                </td>
                <td className="py-2 pr-2">
                  <span className="font-mono text-2xs text-fg-muted">{testCase.key}</span> <span className="font-medium text-fg">{testCase.title}</span>
                  {e.notes && <span className="block truncate text-2xs text-fg-subtle">{e.notes}</span>}
                </td>
                <td className="py-2">
                  <SpecBadge spec={EXECUTION_RESULT[e.result]} />
                </td>
                <td className="py-2 text-2xs text-fg-muted">
                  <span className="font-mono text-fg">{e.firmwareVersion}</span> · {e.chargerModel} {e.hwRevision}
                </td>
                <td className="py-2">
                  {e.issueId ? (
                    <Link to={`/issues/${e.issueId}`} onClick={(ev) => ev.stopPropagation()} className="text-2xs font-semibold text-danger-ink hover:underline">
                      Issue
                    </Link>
                  ) : (
                    <span className="text-fg-subtle">—</span>
                  )}
                </td>
                <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle">{e.executedAt && relativeTime(e.executedAt)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {data?.items.length === 0 && (
          <div className="py-6">
            <EmptyState message="No runs match these filters." icon={FilterX} />
          </div>
        )}
      </div>
      {data && data.total > 0 && (
        <div className="px-3 pb-2">
          <Pagination page={state.page} pageSize={PAGE_SIZE} total={data.total} onPageChange={(p) => update({ page: String(p) })} />
        </div>
      )}
    </>
  )
}

export function ValidationHome() {
  const { state, update } = useValidationParams()
  const { data: plans = [] } = usePlanSummaries()
  const [creating, setCreating] = useState(false)
  const planOptions = plans.map((s) => ({ value: s.plan.id, label: `${s.plan.key} · ${s.plan.release}` }))

  return (
    <>
      <PageHeader
        title="Validation"
        meta="Test plans per release, the case library and every run with its firmware + HW config"
        actions={
          <>
            <ExcelActions defaultPlanId={state.planId || undefined} canExport={plans.length > 0} />
            <Button variant="primary" size="sm" onClick={() => setCreating(true)}>
              <Plus className="size-3.5" aria-hidden />
              New Test Plan
            </Button>
          </>
        }
      />
      {creating && <PlanDialog onClose={() => setCreating(false)} />}
      <Panel bodyClassName="p-0">
        <div className="px-3 pt-3">
          <Segmented<Tab>
            ariaLabel="Validation view"
            value={state.tab}
            onChange={(tab) => update({ tab })}
            options={[
              { value: 'plans', label: 'Test plans', count: plans.length || undefined },
              { value: 'cases', label: 'Test cases' },
              { value: 'executions', label: 'Executions' },
            ]}
          />
        </div>
        {state.tab === 'plans' && <PlansTab />}
        {state.tab === 'cases' && <CasesTab planOptions={planOptions} />}
        {state.tab === 'executions' && <ExecutionsTab planOptions={planOptions} />}
      </Panel>
    </>
  )
}
