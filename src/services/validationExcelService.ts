import type { ParsedWorkbook, PlanQuestion, TestCase, TestPlan, TestSuite, WorkbookCase, WorkbookCaseFields, WorkbookPlan, WorkbookProblem } from '@/types'
import { fromDateInput, toDateInput } from '@/lib/format'
import { BUNDLED_WORKBOOK_FILE, bundledWorkbookPending, db, findOrThrow, loadBundledWorkbook, markBundledWorkbookAdded, nextId, nextKey, nowIso, recordActivity, respond } from './db'
import { buildTestWorkbook, parseTestWorkbook } from './testWorkbook'
import { addExecution, applyEdit, assertPlanOpen, changedFields, executionSummary, isAutomated, latestByCase, nextCaseKey, type NewTestPlan } from './validationService'

/** Placeholder for a plan whose release isn't decided yet. Not offered as the firmware of a run. */
export const FIRMWARE_TBD = 'TBD'

const DEFAULT_DURATION_DAYS = 30

const FIELD_LABEL: Record<keyof WorkbookCaseFields, string> = {
  title: 'title',
  objective: 'objective',
  preconditions: 'preconditions',
  steps: 'steps',
  expected: 'expected result',
  priority: 'priority',
  regression: 'regression',
  testType: 'test type',
  testParameter: 'parameter',
  parameterValue: 'parameter value',
  parameterToConfirm: 'parameter flag',
  testEquipment: 'equipment',
  testInterface: 'interface',
  standard: 'standard',
  automationStatus: 'automation status',
  source: 'source',
  notes: 'notes',
  notesToConfirm: 'note flag',
}

export interface ImportPreview {
  /** How much the file holds. */
  file: { suites: number; cases: number; questions: number }
  newSuites: number
  changedSuites: number
  newCases: number
  changedCases: { key: string; title: string; fields: string[] }[]
  unchangedCases: number
  /** Cases in the plan the file doesn't mention. They stay. */
  notInFile: number
  newQuestions: number
  changedQuestions: number
  /** Results that would become new runs. */
  runs: number
  planFields: string[]
  problems: WorkbookProblem[]
}

export interface ImportResult {
  planId: string
  planKey: string
  created: boolean
  newCases: number
  changedCases: number
  runs: number
  /** Failures recorded from the file have no issue yet. */
  failedRuns: number
}

export interface ReadWorkbook {
  workbook: ParsedWorkbook
  /** The open plan this file belongs to, when it came from an export or carries the same name. */
  suggestedPlanId?: string
  defaults: NewTestPlan
}

const toIso = (date?: string) => (date ? fromDateInput(date) : undefined)

/** Plan fields for a file with no plan of its own: named after the README title, due in a month. */
function planDefaults({ title, plan }: ParsedWorkbook, fileName: string): NewTestPlan {
  const name = plan.name ?? title?.replace(/\s*\(.*?\)\s*$/, '') ?? fileName.replace(/\.[^.]+$/, '')
  const product = plan.product ?? (name.includes(' – ') ? name.split(' – ')[0] : '')
  const targetFirmware = plan.targetFirmware ?? FIRMWARE_TBD
  const due = new Date()
  due.setDate(due.getDate() + DEFAULT_DURATION_DAYS)
  return {
    name,
    product,
    targetFirmware,
    release: plan.release ?? `${product} FW ${targetFirmware}`.trim(),
    status: 'active',
    startDate: toIso(plan.startDate) ?? fromDateInput(toDateInput(nowIso())) ?? nowIso(),
    dueDate: toIso(plan.dueDate) ?? fromDateInput(toDateInput(due.toISOString())) ?? nowIso(),
  }
}

function suggestPlan({ plan, title }: ParsedWorkbook): TestPlan | undefined {
  const open = db.testPlans.filter((p) => p.status === 'draft' || p.status === 'active')
  const name = plan.name ?? title?.replace(/\s*\(.*?\)\s*$/, '')
  return open.find((p) => plan.key && p.key === plan.key) ?? open.find((p) => p.name === name)
}

function planPatch(sheet: WorkbookPlan, plan: TestPlan): Partial<TestPlan> {
  // A Plan sheet describes the plan it was exported from, not one the user pointed the file at.
  if (sheet.key !== plan.key) return {}
  const patch: Partial<TestPlan> = {}
  if (sheet.name) patch.name = sheet.name
  if (sheet.release) patch.release = sheet.release
  if (sheet.product) patch.product = sheet.product
  if (sheet.targetFirmware) patch.targetFirmware = sheet.targetFirmware
  if (sheet.startDate && sheet.startDate !== toDateInput(plan.startDate)) patch.startDate = toIso(sheet.startDate)
  if (sheet.dueDate && sheet.dueDate !== toDateInput(plan.dueDate)) patch.dueDate = toIso(sheet.dueDate)
  return patch
}

/** What a file would do to a plan (or to a new one when `plan` is undefined). Changes nothing. */
function diff(workbook: ParsedWorkbook, plan: TestPlan | undefined) {
  const suites = plan ? db.testSuites.filter((s) => s.planId === plan.id) : []
  const suiteIds = new Set(suites.map((s) => s.id))
  const cases = plan ? db.testCases.filter((c) => suiteIds.has(c.suiteId)) : []
  const byKey = new Map(cases.map((c) => [c.key, c]))
  const latest = plan ? latestByCase(plan.id) : undefined
  const findSuite = (ref?: string) => (ref ? suites.find((s) => s.key === ref || s.name === ref) : undefined)
  const problems: WorkbookProblem[] = [...workbook.problems]

  const suiteChanges = workbook.suites.map((row) => {
    const existing = findSuite(row.key) ?? findSuite(row.fields.name)
    return { row, existing, fields: existing ? changedFields<TestSuite>(existing, row.fields) : [] }
  })

  const caseChanges: { row: WorkbookCase; existing?: TestCase; fields: string[]; moved: boolean; recordRun: boolean }[] = []
  for (const row of workbook.cases) {
    const existing = row.key ? byKey.get(row.key) : undefined
    if (!existing && !row.suiteKey) {
      problems.push({ sheet: 'Test Cases', row: row.row, message: `${row.key ?? row.fields.title}: a new case needs a Suite ID, row skipped.` })
      continue
    }
    const moved = Boolean(existing && row.suiteKey && findSuite(row.suiteKey)?.id !== existing.suiteId)
    const run = row.run
    const last = existing && latest?.get(existing.id)
    const sameRun = last?.executedAt && run && last.result === run.result && last.firmwareVersion === run.firmwareVersion && last.chargerModel === run.chargerModel && last.hwRevision === run.hwRevision && (last.notes ?? '') === (run.notes ?? '')
    caseChanges.push({ row, existing, moved, fields: existing ? changedFields<TestCase>(existing, row.fields) : [], recordRun: Boolean(run && !sameRun) })
  }

  const questionChanges = workbook.questions.map((row) => {
    const existing = plan?.questions?.find((q) => q.number === row.number)
    return { row, existing, changed: existing ? changedFields<PlanQuestion>(existing, { related: row.related, question: row.question, answer: row.answer }).length > 0 : false }
  })

  return { cases, suiteChanges, caseChanges, questionChanges, problems }
}

function previewOf(workbook: ParsedWorkbook, plan: TestPlan | undefined): ImportPreview {
  const { cases, suiteChanges, caseChanges, questionChanges, problems } = diff(workbook, plan)
  const inFile = new Set(caseChanges.map((c) => c.existing?.id))
  const changed = caseChanges.filter((c) => c.existing && (c.fields.length || c.moved))
  const blockedRuns = plan && plan.status !== 'active' ? caseChanges.filter((c) => c.recordRun) : []
  for (const c of blockedRuns) problems.push({ sheet: 'Test Cases', row: c.row.row, message: `${c.row.key}: result not recorded, because ${plan?.key} is not active.` })

  return {
    file: { suites: workbook.suites.length, cases: workbook.cases.length, questions: workbook.questions.length },
    newSuites: suiteChanges.filter((s) => !s.existing).length,
    changedSuites: suiteChanges.filter((s) => s.existing && s.fields.length).length,
    newCases: caseChanges.filter((c) => !c.existing).length,
    changedCases: changed.map((c) => ({
      key: c.existing?.key ?? '',
      title: c.row.fields.title ?? c.existing?.title ?? '',
      fields: [...c.fields.map((f) => FIELD_LABEL[f as keyof WorkbookCaseFields] ?? f), ...(c.moved ? ['suite'] : [])],
    })),
    unchangedCases: caseChanges.filter((c) => c.existing && !c.fields.length && !c.moved).length,
    notInFile: cases.filter((c) => !inFile.has(c.id)).length,
    newQuestions: questionChanges.filter((q) => !q.existing).length,
    changedQuestions: questionChanges.filter((q) => q.changed).length,
    runs: blockedRuns.length ? 0 : caseChanges.filter((c) => c.recordRun).length,
    planFields: plan ? changedFields(plan, planPatch(workbook.plan, plan)) : [],
    problems,
  }
}

function newPlanRecord(input: NewTestPlan): TestPlan {
  const now = nowIso()
  const plan: TestPlan = { ...input, id: nextId('tp'), key: nextKey(db.testPlans.map((p) => p.key), 'TP', 2), suiteIds: [], createdAt: now, updatedAt: now, links: [] }
  db.testPlans.push(plan)
  return plan
}

function applyImport(workbook: ParsedWorkbook, target: TestPlan | undefined, newPlan: NewTestPlan, fileName: string): ImportResult {
  const created = !target
  const { suiteChanges, caseChanges, questionChanges } = diff(workbook, target)
  const plan = target ?? newPlanRecord(newPlan)
  assertPlanOpen(plan)
  const now = nowIso()

  const planFields = target ? applyEdit(plan, planPatch(workbook.plan, plan)) : []

  // Suites, remembering each by the key and name the case rows use.
  const suiteByRef = new Map<string, TestSuite>()
  for (const s of db.testSuites.filter((x) => x.planId === plan.id)) {
    suiteByRef.set(s.key, s)
    suiteByRef.set(s.name, s)
  }
  let newSuites = 0
  for (const { row, existing } of suiteChanges) {
    let suite = existing
    if (suite) {
      applyEdit<TestSuite>(suite, row.fields)
    } else {
      suite = {
        id: nextId('ts'),
        key: row.key ?? nextKey(db.testSuites.map((s) => s.key), 'TS'),
        name: row.fields.name ?? row.key ?? '',
        description: row.fields.description ?? '',
        standard: row.fields.standard,
        source: row.fields.source,
        planId: plan.id,
        caseIds: [],
        createdAt: now,
        updatedAt: now,
        links: [],
      }
      db.testSuites.push(suite)
      plan.suiteIds.push(suite.id)
      newSuites += 1
    }
    suiteByRef.set(suite.key, suite)
    suiteByRef.set(suite.name, suite)
    if (row.key) suiteByRef.set(row.key, suite)
    if (row.fields.name) suiteByRef.set(row.fields.name, suite)
  }

  // Cases. Rows with an ID go first, so a generated ID can't take one the file uses further down.
  const ordered = [...caseChanges.filter((c) => c.row.key), ...caseChanges.filter((c) => !c.row.key)]
  const ownerOf = new Map(caseChanges.map((c) => [c.row, c.existing]))
  let newCases = 0
  let changedCases = 0
  for (const change of ordered) {
    const { row, existing, moved } = change
    const suite = row.suiteKey ? suiteByRef.get(row.suiteKey) : undefined
    if (existing) {
      const fields = applyEdit<TestCase>(existing, row.fields)
      if (moved && suite) {
        const from = findOrThrow(db.testSuites, existing.suiteId, 'Test suite')
        from.caseIds = from.caseIds.filter((id) => id !== existing.id)
        suite.caseIds.push(existing.id)
        existing.suiteId = suite.id
        existing.updatedAt = now
        fields.push('suite')
      }
      existing.automated = isAutomated(existing)
      if (fields.length) {
        changedCases += 1
        recordActivity({ type: 'test_case', id: existing.id }, { action: 'updated', summary: `Excel import updated ${fields.map((f) => FIELD_LABEL[f as keyof WorkbookCaseFields] ?? f).join(', ')}` })
      }
    } else if (suite) {
      const base: Omit<TestCase, 'id' | 'key' | 'automated' | 'createdAt' | 'updatedAt'> = {
        title: '',
        suiteId: suite.id,
        objective: '',
        preconditions: [],
        steps: [],
        expected: '',
        priority: 'medium',
        regression: false,
        links: [],
      }
      const testCase: TestCase = { ...base, ...row.fields, id: nextId('tc'), key: row.key ?? nextCaseKey(suite), automated: false, createdAt: now, updatedAt: now }
      testCase.automated = isAutomated(testCase)
      db.testCases.push(testCase)
      suite.caseIds.push(testCase.id)
      ownerOf.set(row, testCase)
      newCases += 1
      // A brand-new plan gets one summary event below; 300 "created" rows would bury everything else.
      if (!created) recordActivity({ type: 'test_case', id: testCase.id }, { action: 'created', summary: `Created ${testCase.key} in ${suite.key} from Excel: ${testCase.title}` })
    }
  }

  // Questions.
  const questions = plan.questions ?? (plan.questions = [])
  let nextNumber = questions.reduce((n, q) => Math.max(n, q.number), 0)
  for (const { row, existing } of questionChanges) {
    if (existing) Object.assign(existing, { related: row.related, question: row.question, answer: row.answer })
    else questions.push({ id: nextId('pq'), number: row.number ?? (nextNumber += 1), related: row.related, question: row.question, answer: row.answer })
  }

  // Results typed into the sheet become runs, like the Record dialog (an active plan only).
  let runs = 0
  let failedRuns = 0
  if (plan.status === 'active') {
    for (const { row, recordRun } of caseChanges) {
      const testCase = ownerOf.get(row)
      if (!recordRun || !row.run || !testCase) continue
      const execution = addExecution({ caseId: testCase.id, product: plan.product, ...row.run }, testCase, plan)
      recordActivity({ type: 'test_execution', id: execution.id }, { action: 'executed', to: execution.result, summary: executionSummary(execution, testCase) })
      runs += 1
      if (execution.result === 'fail') failedRuns += 1
    }
  }

  plan.updatedAt = now
  const count = (n: number, noun: string) => n && `${n} ${noun}${n === 1 ? '' : 's'}`
  const parts = [
    count(newSuites, 'new suite'),
    count(suiteChanges.filter((s) => s.existing && s.fields.length).length, 'suite') && 'suite details',
    count(newCases, 'new case'),
    changedCases && `${count(changedCases, 'case')} changed`,
    count(runs, 'result'),
    count(questionChanges.filter((q) => !q.existing || q.changed).length, 'question'),
    planFields.length && 'plan details',
  ].filter(Boolean)
  recordActivity(
    { type: 'test_plan', id: plan.id },
    { action: created ? 'created' : 'updated', summary: `Imported ${fileName}${created ? ` as ${plan.key}` : ''}: ${parts.join(', ') || 'no changes'}` },
  )
  return { planId: plan.id, planKey: plan.key, created, newCases, changedCases, runs, failedRuns }
}

/** Excel import and export for validation. Import always previews first and never deletes. */
export const validationExcelService = {
  /** Reads a file. Nothing is saved until `importWorkbook`. */
  async read(file: ArrayBuffer, fileName: string): Promise<ReadWorkbook> {
    const workbook = await parseTestWorkbook(file)
    return respond({ workbook, suggestedPlanId: suggestPlan(workbook)?.id, defaults: planDefaults(workbook, fileName) })
  },

  /** What importing into a plan (or a new plan, with no id) would do. */
  preview(workbook: ParsedWorkbook, planId?: string): Promise<ImportPreview> {
    return respond(previewOf(workbook, planId ? findOrThrow(db.testPlans, planId, 'Test plan') : undefined))
  },

  async importWorkbook(input: { workbook: ParsedWorkbook; planId?: string; newPlan: NewTestPlan; fileName: string }): Promise<ImportResult> {
    const target = input.planId ? findOrThrow(db.testPlans, input.planId, 'Test plan') : undefined
    return respond(applyImport(input.workbook, target, input.newPlan, input.fileName))
  },

  /** One plan as an .xlsx with every current value, including edits and latest results. */
  async exportPlan(planId: string): Promise<{ fileName: string; data: ArrayBuffer }> {
    const plan = findOrThrow(db.testPlans, planId, 'Test plan')
    const latest = latestByCase(planId)
    const issueKey = (id?: string) => (id ? db.issues.find((i) => i.id === id)?.key : undefined)
    const suites = plan.suiteIds.map((sid) => {
      const suite = findOrThrow(db.testSuites, sid, 'Test suite')
      const rows = suite.caseIds.map((cid) => {
        const run = latest.get(cid)
        return { testCase: findOrThrow(db.testCases, cid, 'Test case'), latest: run, issueKey: issueKey(run?.issueId) }
      })
      return { suite, rows }
    })
    const data = await buildTestWorkbook({ plan, suites })
    const slug = plan.name.replace(/[^\w]+/g, '_').replace(/^_|_$/g, '').slice(0, 50)
    return respond({ fileName: `${plan.key}_${slug}_${toDateInput(nowIso())}.xlsx`, data })
  },
}

let addingBundled: Promise<void> | null = null

/**
 * Adds the bundled AC charger test library once (called by storeSync when records are writable).
 * Its data is fetched only then, so it is not part of the JavaScript bundle (B10-003).
 */
export function applyBundledWorkbook(): Promise<void> {
  if (!bundledWorkbookPending()) return Promise.resolve()
  addingBundled ??= loadBundledWorkbook()
    .then((bundled) => {
      if (!bundledWorkbookPending()) return // added meanwhile (another tab, or an import)
      markBundledWorkbookAdded()
      applyImport(bundled, undefined, planDefaults(bundled, BUNDLED_WORKBOOK_FILE), BUNDLED_WORKBOOK_FILE)
    })
    .finally(() => {
      addingBundled = null
    })
  return addingBundled
}
