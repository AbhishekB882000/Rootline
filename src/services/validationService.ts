import type { ChargerConfig, ExecutionResult, Issue, Priority, Severity, TestCase, TestExecution, TestPlan, TestSuite, TestType, WorkbookCaseFields } from '@/types'
import { addBacklinks, CURRENT_USER, db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, recordCollections, respond, type Page, type PageQuery } from './db'
import { issuesService } from './issuesService'

export interface ExecutionQuery {
  planId?: string
  caseId?: string
  result?: ExecutionResult
  /** Only the most recent execution per test case. */
  latestOnly?: boolean
}

export interface PlanSummary {
  plan: TestPlan
  totalCases: number
  counts: Record<ExecutionResult, number>
  /** Share of cases with a pass as latest result (0–1). */
  passRate: number
  /** Share of cases executed at least once (0–1). */
  progress: number
  openIssueIds: string[]
}

export interface CaseRow {
  testCase: TestCase
  /** Latest run in the case's plan (an executed run beats a planned not-executed one). */
  latest?: TestExecution
}

export interface SuiteBoard {
  suite: TestSuite
  rows: CaseRow[]
}

export interface PlanDetail {
  summary: PlanSummary
  suites: SuiteBoard[]
  regression: { total: number; passed: number }
  /** Open issues raised by this plan's latest runs: the release risk list. */
  openIssues: Issue[]
}

export interface CaseDetail {
  testCase: TestCase
  suite: TestSuite
  plan: TestPlan
  /** Newest first. */
  executions: TestExecution[]
}

export interface ExecutionDetail {
  execution: TestExecution
  testCase: TestCase
  plan: TestPlan
}

export interface CaseQuery extends PageQuery {
  search?: string
  planId?: string
  suiteId?: string
  testType?: TestType[]
  /** Filter on latest result. */
  result?: ExecutionResult[]
  regressionOnly?: boolean
  /** Only cases with a yellow value or note still to confirm. */
  toConfirmOnly?: boolean
}

/** An active plan as the dashboard shows it, with progress per suite. */
export interface PlanBoard {
  summary: PlanSummary
  openQuestions: number
  suites: { id: string; key: string; name: string; totalCases: number; counts: Record<ExecutionResult, number> }[]
}

export interface CaseListRow extends CaseRow {
  suite: TestSuite
  plan: TestPlan
}

export interface ExecutionSearchQuery extends PageQuery {
  search?: string
  planId?: string
  result?: ExecutionResult[]
}

export interface ExecutionListRow {
  execution: TestExecution
  testCase: TestCase
  plan: TestPlan
}

export type NewTestPlan = Pick<TestPlan, 'name' | 'release' | 'product' | 'targetFirmware' | 'status' | 'startDate' | 'dueDate'>

export type NewTestCase = WorkbookCaseFields

export type TestPlanEdit = Omit<NewTestPlan, 'status'>

export type TestSuiteEdit = Pick<TestSuite, 'name' | 'description' | 'standard'>

/** The validation records that can be deleted. Deleting one removes what sits under it. */
export interface ValidationTarget {
  type: 'test_plan' | 'test_suite' | 'test_case'
  id: string
}

/** What a delete would remove, shown before the user confirms. */
export interface DeleteImpact {
  suites: number
  cases: number
  /** Recorded results that would be lost. */
  runs: number
  /** Issues that stay but lose their link to the deleted records. */
  linkedIssues: number
}

export interface RecordExecutionInput extends ChargerConfig {
  caseId: string
  result: Exclude<ExecutionResult, 'not_executed'>
  notes?: string
  /** This run retests the fix for an issue. */
  retestOfIssueId?: string
  /** Link a failure to an existing issue. */
  issueId?: string
  /** Raise a new linked issue from this failure. */
  raiseIssue?: { title: string; severity: Severity; priority: Priority; actual: string }
}

const rank = (x: TestExecution) => (x.executedAt ? `1${x.executedAt}` : '0')

function latestPerCase(executions: TestExecution[]): TestExecution[] {
  const latest = new Map<string, TestExecution>()
  for (const e of executions) {
    const current = latest.get(e.caseId)
    // An executed run beats not_executed; otherwise the newest wins.
    if (!current || rank(e) > rank(current)) latest.set(e.caseId, e)
  }
  return [...latest.values()]
}

function filterExecutions(q: ExecutionQuery): TestExecution[] {
  let list = db.testExecutions.filter((e) => !q.planId || e.planId === q.planId).filter((e) => !q.caseId || e.caseId === q.caseId)
  if (q.latestOnly) list = latestPerCase(list)
  return list.filter((e) => !q.result || e.result === q.result).sort((a, b) => rank(b).localeCompare(rank(a)))
}

function summarize(plan: TestPlan): PlanSummary {
  const suites = db.testSuites.filter((s) => s.planId === plan.id)
  const totalCases = suites.reduce((n, s) => n + s.caseIds.length, 0)
  const latest = latestPerCase(db.testExecutions.filter((e) => e.planId === plan.id))
  const counts: Record<ExecutionResult, number> = { pass: 0, fail: 0, blocked: 0, not_executed: 0 }
  for (const e of latest) counts[e.result] += 1
  counts.not_executed += Math.max(0, totalCases - latest.length)
  const issueIds = new Set(latest.map((e) => e.issueId).filter((id): id is string => Boolean(id)))
  const openIssueIds = db.issues.filter((i) => issueIds.has(i.id) && i.status !== 'closed').map((i) => i.id)
  return {
    plan,
    totalCases,
    counts,
    passRate: totalCases ? counts.pass / totalCases : 0,
    progress: totalCases ? (totalCases - counts.not_executed) / totalCases : 0,
    openIssueIds,
  }
}

export function latestByCase(planId: string): Map<string, TestExecution> {
  return new Map(latestPerCase(db.testExecutions.filter((e) => e.planId === planId)).map((e) => [e.caseId, e]))
}

function caseContext(testCase: TestCase): { suite: TestSuite; plan: TestPlan } {
  const suite = findOrThrow(db.testSuites, testCase.suiteId, 'Test suite')
  return { suite, plan: findOrThrow(db.testPlans, suite.planId, 'Test plan') }
}

/** Signed-off and archived plans are the record of what was validated, so their contents are locked. */
export function assertPlanOpen(plan: TestPlan): void {
  if (plan.status === 'signed_off' || plan.status === 'archived') throw new Error(`${plan.key} is ${plan.status === 'archived' ? 'archived' : 'signed off'}, so it can't be changed.`)
}

/** The names of the fields a patch would really change. */
export function changedFields<T>(record: T, patch: Partial<T>): string[] {
  return (Object.keys(patch) as (keyof T)[]).filter((k) => JSON.stringify(record[k]) !== JSON.stringify(patch[k])).map(String)
}

/** Applies an edit and returns the names of the fields that really changed. */
export function applyEdit<T extends { updatedAt: string }>(record: T, patch: Partial<T>): string[] {
  const changed = changedFields(record, patch)
  if (changed.length) Object.assign(record, patch, { updatedAt: nowIso() })
  return changed
}

/** A script link keeps a case automated, whatever its status says. */
export function isAutomated(testCase: Pick<TestCase, 'automationStatus' | 'automationScriptId'>): boolean {
  return testCase.automationStatus === 'automated' || Boolean(testCase.automationScriptId)
}

/** Next ID inside a workbook-style suite (S07 → S07-TC021); other suites use the plain TC-nn sequence. */
export function nextCaseKey(suite: TestSuite): string {
  if (!/^S\d+$/.test(suite.key)) return nextKey(db.testCases.map((c) => c.key), 'TC', 2)
  const numbers = db.testCases.filter((c) => c.suiteId === suite.id).map((c) => Number(c.key.split('-TC')[1]) || 0)
  return `${suite.key}-TC${String(Math.max(0, ...numbers) + 1).padStart(3, '0')}`
}

/** Stores a new run and links it to its case. The caller records the activity. */
export function addExecution(fields: Omit<RecordExecutionInput, 'raiseIssue'>, testCase: TestCase, plan: TestPlan): TestExecution {
  const now = nowIso()
  const id = nextId('te')
  const execution: TestExecution = {
    ...fields,
    id,
    key: nextKey(db.testExecutions.map((e) => e.key), 'EX'),
    planId: plan.id,
    executedBy: CURRENT_USER,
    executedAt: now,
    createdAt: now,
    updatedAt: now,
    links: [{ type: 'test_case', id: testCase.id }],
  }
  if (fields.issueId) execution.links.push({ type: 'issue', id: fields.issueId })
  if (fields.retestOfIssueId && fields.retestOfIssueId !== fields.issueId) execution.links.push({ type: 'issue', id: fields.retestOfIssueId })
  db.testExecutions.push(execution)
  addBacklinks({ type: 'test_execution', id }, execution.links)
  return execution
}

export function executionSummary(execution: TestExecution, testCase: TestCase): string {
  return `${testCase.key} on FW ${execution.firmwareVersion} (${execution.chargerModel} ${execution.hwRevision}): ${execution.result}`
}

/** Progress of every active plan, per suite. */
export function activePlanBoards(): PlanBoard[] {
  return db.testPlans
    .filter((p) => p.status === 'active')
    .map((plan) => {
      const latest = latestByCase(plan.id)
      const suites = plan.suiteIds.map((sid) => {
        const suite = findOrThrow(db.testSuites, sid, 'Test suite')
        const counts: Record<ExecutionResult, number> = { pass: 0, fail: 0, blocked: 0, not_executed: 0 }
        for (const cid of suite.caseIds) counts[latest.get(cid)?.result ?? 'not_executed'] += 1
        return { id: suite.id, key: suite.key, name: suite.name, totalCases: suite.caseIds.length, counts }
      })
      return { summary: summarize(plan), openQuestions: (plan.questions ?? []).filter((q) => !q.answer).length, suites }
    })
}

/** The records a delete would remove: the target and everything under it. */
function deleteScope(target: ValidationTarget) {
  let plan: TestPlan | undefined
  let suites: TestSuite[] = []
  let cases: TestCase[]
  if (target.type === 'test_case') {
    cases = [findOrThrow(db.testCases, target.id, 'Test case')]
  } else {
    if (target.type === 'test_plan') {
      plan = findOrThrow(db.testPlans, target.id, 'Test plan')
      suites = db.testSuites.filter((s) => s.planId === target.id)
    } else {
      suites = [findOrThrow(db.testSuites, target.id, 'Test suite')]
    }
    const suiteIds = new Set(suites.map((s) => s.id))
    cases = db.testCases.filter((c) => suiteIds.has(c.suiteId))
  }
  const caseIds = new Set(cases.map((c) => c.id))
  return { plan, suites, cases, executions: db.testExecutions.filter((e) => caseIds.has(e.caseId)) }
}

function refKeys(scope: ReturnType<typeof deleteScope>): Map<string, string> {
  const keys = new Map<string, string>()
  if (scope.plan) keys.set(`test_plan:${scope.plan.id}`, scope.plan.key)
  for (const s of scope.suites) keys.set(`test_suite:${s.id}`, s.key)
  for (const c of scope.cases) keys.set(`test_case:${c.id}`, c.key)
  for (const e of scope.executions) keys.set(`test_execution:${e.id}`, e.key)
  return keys
}

/** Removes the records and every reference to them; records that lost a link note it on their timeline. */
function removeScope(scope: ReturnType<typeof deleteScope>): void {
  const keys = refKeys(scope)
  const suiteIds = new Set(scope.suites.map((s) => s.id))
  const caseIds = new Set(scope.cases.map((c) => c.id))
  const executionIds = new Set(scope.executions.map((e) => e.id))

  db.testExecutions = db.testExecutions.filter((e) => !executionIds.has(e.id))
  db.testCases = db.testCases.filter((c) => !caseIds.has(c.id))
  db.testSuites = db.testSuites.filter((s) => !suiteIds.has(s.id))
  if (scope.plan) db.testPlans = db.testPlans.filter((p) => p.id !== scope.plan?.id)
  for (const p of db.testPlans) p.suiteIds = p.suiteIds.filter((id) => !suiteIds.has(id))
  for (const s of db.testSuites) s.caseIds = s.caseIds.filter((id) => !caseIds.has(id))
  for (const a of db.automationScripts) a.caseIds = a.caseIds.filter((id) => !caseIds.has(id))

  const now = nowIso()
  for (const [type, records] of recordCollections()) {
    for (const record of records) {
      const lost = record.links.filter((l) => keys.has(`${l.type}:${l.id}`))
      if (!lost.length) continue
      record.links = record.links.filter((l) => !keys.has(`${l.type}:${l.id}`))
      record.updatedAt = now
      recordActivity({ type, id: record.id }, { action: 'updated', summary: `Linked ${lost.map((l) => keys.get(`${l.type}:${l.id}`)).join(', ')} deleted` })
    }
  }
}

export const validationService = {
  listPlans(): Promise<TestPlan[]> {
    return respond([...db.testPlans].sort((a, b) => a.dueDate.localeCompare(b.dueDate)))
  },

  getPlan(id: string): Promise<TestPlan> {
    return respond(findOrThrow(db.testPlans, id, 'Test plan'))
  },

  /** Active plans only (dashboard). */
  planSummaries(): Promise<PlanSummary[]> {
    return respond(db.testPlans.filter((p) => p.status === 'active').map(summarize))
  },

  /** Every plan, active first, then by due date. */
  listPlanSummaries(): Promise<PlanSummary[]> {
    const order = { active: 0, draft: 1, signed_off: 2, archived: 3 } as const
    return respond(
      [...db.testPlans].sort((a, b) => order[a.status] - order[b.status] || a.dueDate.localeCompare(b.dueDate)).map(summarize),
    )
  },

  getPlanDetail(id: string): Promise<PlanDetail> {
    const plan = findOrThrow(db.testPlans, id, 'Test plan')
    const latest = latestByCase(id)
    const suites = plan.suiteIds.map((sid) => {
      const suite = findOrThrow(db.testSuites, sid, 'Test suite')
      const rows = suite.caseIds.map((cid) => ({ testCase: findOrThrow(db.testCases, cid, 'Test case'), latest: latest.get(cid) }))
      return { suite, rows }
    })
    const regressionRows = suites.flatMap((s) => s.rows).filter((r) => r.testCase.regression)
    const summary = summarize(plan)
    return respond({
      summary,
      suites,
      regression: { total: regressionRows.length, passed: regressionRows.filter((r) => r.latest?.result === 'pass').length },
      openIssues: db.issues.filter((i) => summary.openIssueIds.includes(i.id)),
    })
  },

  listSuites(planId?: string): Promise<TestSuite[]> {
    return respond(db.testSuites.filter((s) => !planId || s.planId === planId))
  },

  getSuite(id: string): Promise<TestSuite> {
    return respond(findOrThrow(db.testSuites, id, 'Test suite'))
  },

  listCases(query: { suiteId?: string; search?: string } = {}): Promise<TestCase[]> {
    return respond(
      db.testCases.filter((c) => !query.suiteId || c.suiteId === query.suiteId).filter((c) => matchesText(query.search, c.key, c.title, c.objective)),
    )
  },

  /** Case library across plans, with each case's latest result. */
  searchCases(q: CaseQuery = {}): Promise<Page<CaseListRow>> {
    const latestCache = new Map<string, Map<string, TestExecution>>()
    const rows: CaseListRow[] = []
    for (const testCase of db.testCases) {
      const { suite, plan } = caseContext(testCase)
      if (q.planId && plan.id !== q.planId) continue
      if (q.suiteId && suite.id !== q.suiteId) continue
      if (q.testType?.length && !(testCase.testType && q.testType.includes(testCase.testType))) continue
      if (q.regressionOnly && !testCase.regression) continue
      if (q.toConfirmOnly && !testCase.parameterToConfirm && !testCase.notesToConfirm) continue
      if (!matchesText(q.search, testCase.key, testCase.title, testCase.objective, suite.name, testCase.testParameter, testCase.testEquipment, testCase.testInterface, testCase.standard, testCase.notes)) continue
      if (!latestCache.has(plan.id)) latestCache.set(plan.id, latestByCase(plan.id))
      const latest = latestCache.get(plan.id)?.get(testCase.id)
      if (q.result?.length && !q.result.includes(latest?.result ?? 'not_executed')) continue
      rows.push({ testCase, suite, plan, latest })
    }
    return respond(paginate(rows, q))
  },

  getCase(id: string): Promise<TestCase> {
    return respond(findOrThrow(db.testCases, id, 'Test case'))
  },

  getCaseDetail(id: string): Promise<CaseDetail> {
    const testCase = findOrThrow(db.testCases, id, 'Test case')
    return respond({ testCase, ...caseContext(testCase), executions: filterExecutions({ caseId: id }) })
  },

  getExecution(id: string): Promise<ExecutionDetail> {
    const execution = findOrThrow(db.testExecutions, id, 'Execution')
    const testCase = findOrThrow(db.testCases, execution.caseId, 'Test case')
    return respond({ execution, testCase, plan: findOrThrow(db.testPlans, execution.planId, 'Test plan') })
  },

  listExecutions(query: ExecutionQuery = {}): Promise<TestExecution[]> {
    return respond(filterExecutions(query))
  },

  /** Executed runs (newest first), for the executions log. */
  searchExecutions(q: ExecutionSearchQuery = {}): Promise<Page<ExecutionListRow>> {
    const rows = filterExecutions({ planId: q.planId })
      .filter((e) => e.executedAt)
      .filter((e) => !q.result?.length || q.result.includes(e.result))
      .map((execution) => ({
        execution,
        testCase: findOrThrow(db.testCases, execution.caseId, 'Test case'),
        plan: findOrThrow(db.testPlans, execution.planId, 'Test plan'),
      }))
      .filter((r) => matchesText(q.search, r.execution.key, r.testCase.key, r.testCase.title, r.execution.firmwareVersion, r.execution.notes))
    return respond(paginate(rows, q))
  },

  /**
   * Records a run against a firmware + HW config. A failure can raise a new linked issue
   * (pre-filled from the test case) or link an existing one; a retest is noted on the issue's timeline.
   */
  async recordExecution(input: RecordExecutionInput): Promise<TestExecution> {
    const testCase = findOrThrow(db.testCases, input.caseId, 'Test case')
    const { plan } = caseContext(testCase)
    const { raiseIssue, ...fields } = input
    const execution = addExecution(fields, testCase, plan)
    const { id } = execution

    if (raiseIssue && input.result === 'fail') {
      const issue = await issuesService.create({
        title: raiseIssue.title,
        description: `Raised from ${execution.key}: ${testCase.key} ${testCase.title} (${plan.release}).`,
        source: 'validation',
        severity: raiseIssue.severity,
        priority: raiseIssue.priority,
        product: input.product,
        chargerModel: input.chargerModel,
        hwRevision: input.hwRevision,
        firmwareVersion: input.firmwareVersion,
        reproSteps: testCase.steps,
        expected: testCase.expected,
        actual: raiseIssue.actual,
        impact: `Fails ${testCase.key} in ${plan.key}; blocks ${plan.release} sign-off.`,
        owner: CURRENT_USER,
        tags: [],
        links: [
          { type: 'test_execution', id },
          { type: 'test_case', id: testCase.id },
          { type: 'test_plan', id: plan.id },
        ],
      })
      execution.issueId = issue.id
    }

    recordActivity(
      { type: 'test_execution', id },
      {
        action: 'executed',
        to: execution.result,
        summary: executionSummary(execution, testCase),
        related: execution.issueId ? { type: 'issue', id: execution.issueId } : undefined,
      },
    )
    if (input.retestOfIssueId) {
      recordActivity(
        { type: 'issue', id: input.retestOfIssueId },
        { action: 'verified', to: execution.result, summary: `Retest ${execution.key} on FW ${execution.firmwareVersion}: ${execution.result}`, related: { type: 'test_execution', id } },
      )
    }
    return respond(execution)
  },

  createPlan(input: NewTestPlan): Promise<TestPlan> {
    const now = nowIso()
    const plan: TestPlan = { ...input, id: nextId('tp'), key: nextKey(db.testPlans.map((p) => p.key), 'TP', 2), suiteIds: [], createdAt: now, updatedAt: now, links: [] }
    db.testPlans.push(plan)
    recordActivity({ type: 'test_plan', id: plan.id }, { action: 'created', summary: `Created ${plan.key}: ${plan.name}` })
    return respond(plan)
  },

  /** Draft → active (start executing) or active → archived. Sign-off has its own method. */
  setPlanStatus(planId: string, to: 'active' | 'archived' | 'draft'): Promise<TestPlan> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    const from = plan.status
    plan.status = to
    plan.updatedAt = nowIso()
    recordActivity({ type: 'test_plan', id: planId }, { action: 'status_changed', from, to, summary: `Status ${from} → ${to}` })
    return respond(plan)
  },

  createSuite(planId: string, input: TestSuiteEdit): Promise<TestSuite> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    const now = nowIso()
    const suite: TestSuite = { ...input, id: nextId('ts'), key: nextKey(db.testSuites.map((s) => s.key), 'TS'), planId, caseIds: [], createdAt: now, updatedAt: now, links: [] }
    db.testSuites.push(suite)
    plan.suiteIds.push(suite.id)
    plan.updatedAt = now
    recordActivity({ type: 'test_plan', id: planId }, { action: 'updated', summary: `Added suite ${suite.key}: ${suite.name}` })
    return respond(suite)
  },

  createCase(suiteId: string, input: NewTestCase): Promise<TestCase> {
    const suite = findOrThrow(db.testSuites, suiteId, 'Test suite')
    const now = nowIso()
    const testCase: TestCase = {
      ...input,
      id: nextId('tc'),
      key: nextCaseKey(suite),
      suiteId,
      automated: isAutomated(input),
      createdAt: now,
      updatedAt: now,
      links: [],
    }
    db.testCases.push(testCase)
    suite.caseIds.push(testCase.id)
    recordActivity({ type: 'test_case', id: testCase.id }, { action: 'created', summary: `Created ${testCase.key} in ${suite.key}: ${testCase.title}` })
    return respond(testCase)
  },

  async updatePlan(planId: string, patch: TestPlanEdit): Promise<TestPlan> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    assertPlanOpen(plan)
    const changed = applyEdit(plan, patch)
    if (changed.length) recordActivity({ type: 'test_plan', id: planId }, { action: 'updated', summary: `Updated ${changed.join(', ')}` })
    return respond(plan)
  },

  async updateSuite(suiteId: string, patch: TestSuiteEdit): Promise<TestSuite> {
    const suite = findOrThrow(db.testSuites, suiteId, 'Test suite')
    assertPlanOpen(findOrThrow(db.testPlans, suite.planId, 'Test plan'))
    const changed = applyEdit(suite, patch)
    if (changed.length) recordActivity({ type: 'test_plan', id: suite.planId }, { action: 'updated', summary: `Updated ${suite.key} ${changed.join(', ')}` })
    return respond(suite)
  },

  async updateCase(caseId: string, patch: NewTestCase): Promise<TestCase> {
    const testCase = findOrThrow(db.testCases, caseId, 'Test case')
    assertPlanOpen(caseContext(testCase).plan)
    const changed = applyEdit(testCase, patch)
    testCase.automated = isAutomated(testCase)
    if (changed.length) recordActivity({ type: 'test_case', id: caseId }, { action: 'updated', summary: `Updated ${changed.join(', ')}` })
    return respond(testCase)
  },

  /** Answers an open question on a plan. An empty answer reopens it. */
  async answerQuestion(planId: string, questionId: string, answer: string): Promise<TestPlan> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    assertPlanOpen(plan)
    const question = findOrThrow(plan.questions ?? [], questionId, 'Question')
    question.answer = answer.trim() || undefined
    plan.updatedAt = nowIso()
    recordActivity({ type: 'test_plan', id: planId }, { action: 'updated', summary: question.answer ? `Answered question ${question.number}: ${question.answer}` : `Reopened question ${question.number}` })
    return respond(plan)
  },

  async deleteImpact(target: ValidationTarget): Promise<DeleteImpact> {
    const scope = deleteScope(target)
    const keys = refKeys(scope)
    return respond({
      suites: scope.suites.length,
      cases: scope.cases.length,
      runs: scope.executions.filter((e) => e.executedAt).length,
      linkedIssues: db.issues.filter((i) => i.links.some((l) => keys.has(`${l.type}:${l.id}`))).length,
    })
  },

  /**
   * Deletes a plan, suite or case with everything under it. A plan can always be deleted; a suite or
   * case can't be taken out of a signed-off or archived plan. Linked issues stay, without the link.
   */
  async deleteRecord(target: ValidationTarget): Promise<void> {
    const scope = deleteScope(target)
    let label: string
    let owner: ValidationTarget
    if (scope.plan) {
      label = `${scope.plan.key}: ${scope.plan.name}`
      owner = target
    } else if (target.type === 'test_suite') {
      const suite = scope.suites[0]
      assertPlanOpen(findOrThrow(db.testPlans, suite.planId, 'Test plan'))
      label = `${suite.key}: ${suite.name}`
      owner = { type: 'test_plan', id: suite.planId }
    } else {
      const testCase = scope.cases[0]
      const { plan } = caseContext(testCase)
      assertPlanOpen(plan)
      label = `${testCase.key}: ${testCase.title}`
      owner = { type: 'test_plan', id: plan.id }
    }
    const runs = scope.executions.filter((e) => e.executedAt).length
    removeScope(scope)
    recordActivity(owner, { action: 'deleted', summary: `Deleted ${label}${runs ? ` and ${runs} recorded run${runs > 1 ? 's' : ''}` : ''}` })
    return respond(undefined)
  },

  /** Release sign-off. A note is required when signing off with failures, blocked or unrun cases. */
  signOff(planId: string, note?: string): Promise<TestPlan> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    if (plan.status !== 'active') return Promise.reject(new Error(`${plan.key} is not active.`))
    const s = summarize(plan)
    const clean = s.counts.fail === 0 && s.counts.blocked === 0 && s.counts.not_executed === 0 && s.openIssueIds.length === 0
    if (!clean && !note?.trim()) return Promise.reject(new Error('Signing off with open risks needs a note explaining why.'))
    plan.status = 'signed_off'
    plan.signedOffBy = CURRENT_USER
    plan.signedOffAt = plan.updatedAt = nowIso()
    recordActivity(
      { type: 'test_plan', id: planId },
      {
        action: 'signed_off',
        from: 'active',
        to: 'signed_off',
        summary: `Signed off ${plan.release}: ${s.counts.pass}/${s.totalCases} pass${note?.trim() ? `. ${note.trim()}` : ''}`,
      },
    )
    return respond(plan)
  },
}
