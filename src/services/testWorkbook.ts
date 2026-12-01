/**
 * The Excel format of a test plan, both ways: file ↔ plain data. Touches no store, so the app and
 * scripts/generate-bundled-workbook.ts read files the same way. Columns are found by header, so they
 * can be reordered in Excel. ExcelJS is loaded only when a file is actually read or written.
 */
import type { AutomationStatus, ParsedWorkbook, Priority, TestCase, TestExecution, TestPlan, TestSuite, TestType, WorkbookCase, WorkbookCaseFields, WorkbookRun, WorkbookSuite } from '@/types'
import type { Cell, CellValue, DataValidation, Row, Workbook, Worksheet } from 'exceljs'
import { toDateInput } from '@/lib/format'

export interface WorkbookExport {
  plan: TestPlan
  suites: { suite: TestSuite; rows: { testCase: TestCase; latest?: TestExecution; issueKey?: string }[] }[]
}

const PRIORITY_LABEL: Record<Priority, string> = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low' }
const TEST_TYPE_LABEL: Record<TestType, string> = { hil: 'HIL', software: 'Software', lab: 'Lab' }
const AUTOMATION_LABEL: Record<AutomationStatus, string> = { planned: 'Planned', in_progress: 'In Progress', automated: 'Automated', manual: 'Manual' }
const RESULT_LABEL: Record<WorkbookRun['result'], string> = { pass: 'Pass', fail: 'Fail', blocked: 'Blocked' }

/** Plain text columns of the Test Cases sheet. */
const TEXT_COLUMNS = [
  ['Objective', 'objective'],
  ['Expected Result', 'expected'],
  ['Test Parameter', 'testParameter'],
  ['Parameter Value', 'parameterValue'],
  ['Test Equipment', 'testEquipment'],
  ['Interface', 'testInterface'],
  ['Standard / Reference', 'standard'],
  ['Source', 'source'],
  ['Notes / Assumptions', 'notes'],
] as const

/** The Plan sheet: label → field. */
const PLAN_ROWS = [
  ['Plan Key', 'key'],
  ['Plan Name', 'name'],
  ['Release', 'release'],
  ['Product', 'product'],
  ['Target Firmware', 'targetFirmware'],
  ['Start Date', 'startDate'],
  ['Due Date', 'dueDate'],
] as const

const CASES_SHEET = 'Test Cases'

async function newWorkbook(): Promise<Workbook> {
  const mod = await import('exceljs')
  const Excel = (mod as unknown as { default?: typeof mod }).default ?? mod
  return new Excel.Workbook()
}

/** Reads `value` as an option of `labels`, ignoring case and spacing. */
function fromLabel<K extends string>(labels: Record<K, string>, value: string): K | undefined {
  const wanted = value.toLowerCase().replace(/[\s_-]+/g, '')
  return (Object.keys(labels) as K[]).find((k) => labels[k].toLowerCase().replace(/\s+/g, '') === wanted)
}

function cellText(value: CellValue): string {
  if (value === null || value === undefined) return ''
  if (value instanceof Date) return value.toISOString().slice(0, 10)
  if (typeof value === 'object') {
    if ('richText' in value) return value.richText.map((r) => r.text).join('').trim()
    if ('formula' in value || 'sharedFormula' in value) return cellText(value.result as CellValue)
    if ('text' in value) return cellText(value.text)
    return ''
  }
  return String(value).replace(/\r\n/g, '\n').trim()
}

/** Yellow marks a value to confirm. Any solid yellow counts, so a cell can be flagged by hand in Excel. */
function isYellow(cell: Cell): boolean {
  const fill = cell.fill
  if (fill?.type !== 'pattern' || fill.pattern !== 'solid') return false
  const argb = fill.fgColor?.argb
  if (!argb || argb.length !== 8) return false
  const [r, g, b] = [2, 4, 6].map((i) => parseInt(argb.slice(i, i + 2), 16))
  return r >= 0xe0 && g >= 0xc0 && b <= 0xd8
}

/** Lower-cased header → column number, from row 1. */
function headers(ws: Worksheet): Map<string, number> {
  const map = new Map<string, number>()
  ws.getRow(1).eachCell((cell, col) => {
    const name = cellText(cell.value).toLowerCase()
    if (name) map.set(name, col)
  })
  return map
}

/** A way to read one row by column header. `has` tells a missing column from a blank cell. */
function rowReader(row: Row, columns: Map<string, number>) {
  const col = (header: string) => columns.get(header.toLowerCase())
  return {
    has: (header: string) => col(header) !== undefined,
    text: (header: string) => {
      const c = col(header)
      return c ? cellText(row.getCell(c).value) : ''
    },
    yellow: (header: string) => {
      const c = col(header)
      return c ? isYellow(row.getCell(c)) : false
    },
  }
}

const stripStepNumber = (s: string) => s.replace(/^\s*\d+[.)]\s*/, '').trim()
const isYes = (s: string) => /^(y|yes|true|1|x)$/i.test(s)

function parseRun(r: ReturnType<typeof rowReader>, rowNumber: number, problems: ParsedWorkbook['problems']): WorkbookRun | undefined {
  const value = r.text('Result')
  if (!value || /^(not[ _]?run|not[ _]?executed)$/i.test(value)) return undefined
  const result = fromLabel(RESULT_LABEL, value)
  if (!result) {
    problems.push({ sheet: CASES_SHEET, row: rowNumber, message: `Result "${value}" is not Pass, Fail or Blocked. No run recorded.` })
    return undefined
  }
  const [firmwareVersion, chargerModel, hwRevision] = [r.text('Firmware'), r.text('Charger Model'), r.text('HW Revision')]
  if (!firmwareVersion || !chargerModel || !hwRevision) {
    problems.push({ sheet: CASES_SHEET, row: rowNumber, message: 'A result needs Firmware, Charger Model and HW Revision. No run recorded.' })
    return undefined
  }
  return { result, firmwareVersion, chargerModel, hwRevision, notes: r.text('Run Notes') || undefined }
}

function parseCases(ws: Worksheet, problems: ParsedWorkbook['problems']): WorkbookCase[] {
  const columns = headers(ws)
  const cases: WorkbookCase[] = []
  const seen = new Set<string>()
  const complain = (row: number, message: string) => problems.push({ sheet: ws.name, row, message })

  ws.eachRow((row, n) => {
    if (n === 1) return
    const r = rowReader(row, columns)
    const key = r.text('Case ID') || undefined
    const title = r.text('Test Case Title')
    if (!key && !title) return
    if (!title) return complain(n, `${key}: no title, row skipped.`)
    if (key && seen.has(key)) return complain(n, `${key} appears more than once, row skipped.`)
    if (key) seen.add(key)

    const fields: Partial<WorkbookCaseFields> = { title }
    for (const [header, field] of TEXT_COLUMNS) {
      if (!r.has(header)) continue
      const required = field === 'objective' || field === 'expected'
      fields[field] = r.text(header) || (required ? '' : undefined)
    }
    if (r.has('Preconditions')) fields.preconditions = r.text('Preconditions').split(/[;\n]/).map((s) => s.trim()).filter(Boolean)
    if (r.has('Test Steps')) fields.steps = r.text('Test Steps').split('\n').map(stripStepNumber).filter(Boolean)
    if (r.has('Parameter Value')) fields.parameterToConfirm = r.yellow('Parameter Value') || undefined
    if (r.has('Notes / Assumptions')) fields.notesToConfirm = r.yellow('Notes / Assumptions') || undefined
    if (r.has('Regression')) fields.regression = isYes(r.text('Regression'))

    /** Blank clears the field; a value that isn't an option leaves it alone and says so. */
    const option = <K extends string>(header: string, labels: Record<K, string>, assign: (v: K | undefined) => void) => {
      if (!r.has(header)) return
      const value = r.text(header)
      const parsed = fromLabel(labels, value)
      if (value && !parsed) complain(n, `${key ?? title}: ${header} "${value}" is not one of ${Object.values(labels).join(', ')}, left unchanged.`)
      else assign(parsed)
    }
    option('Test Type', TEST_TYPE_LABEL, (v) => (fields.testType = v))
    option('Automation Status', AUTOMATION_LABEL, (v) => (fields.automationStatus = v))
    option('Priority', PRIORITY_LABEL, (v) => {
      if (v) fields.priority = v
    })

    cases.push({ row: n, key, suiteKey: r.text('Suite ID') || r.text('Suite Name') || undefined, fields, run: parseRun(r, n, problems) })
  })
  return cases
}

/** Suites from the Suites sheet, then any the case rows mention that it doesn't list. */
function parseSuites(wb: Workbook, casesSheet: Worksheet): WorkbookSuite[] {
  const suites: WorkbookSuite[] = []
  const known = new Set<string>()
  const add = (suite: WorkbookSuite) => {
    const ref = suite.key ?? suite.fields.name
    if (!ref || known.has(ref)) return
    known.add(ref)
    if (suite.fields.name) known.add(suite.fields.name)
    suites.push(suite)
  }

  const sheet = wb.worksheets.find((ws) => ws !== casesSheet && headers(ws).has('suite name'))
  if (sheet) {
    const columns = headers(sheet)
    sheet.eachRow((row, n) => {
      if (n === 1) return
      const r = rowReader(row, columns)
      const [key, name] = [r.text('Suite ID'), r.text('Suite Name')]
      if (!key && !name) return // blank row, or the Total row
      const fields: WorkbookSuite['fields'] = { name: name || key }
      if (r.has('Description')) fields.description = r.text('Description')
      if (r.has('Standard / Reference')) fields.standard = r.text('Standard / Reference') || undefined
      if (r.has('Source')) fields.source = r.text('Source') || undefined
      add({ key: key || undefined, fields })
    })
  }

  const columns = headers(casesSheet)
  casesSheet.eachRow((row, n) => {
    if (n === 1) return
    const r = rowReader(row, columns)
    const [key, name] = [r.text('Suite ID'), r.text('Suite Name')]
    if (key || name) add({ key: key || undefined, fields: { name: name || key } })
  })
  return suites
}

function parseQuestions(wb: Workbook): ParsedWorkbook['questions'] {
  const sheet = wb.worksheets.find((ws) => headers(ws).has('question'))
  if (!sheet) return []
  const columns = headers(sheet)
  const questions: ParsedWorkbook['questions'] = []
  sheet.eachRow((row, n) => {
    if (n === 1) return
    const r = rowReader(row, columns)
    const question = r.text('Question')
    if (!question) return
    questions.push({ number: Number(r.text('#')) || undefined, related: r.text('Related'), question, answer: r.text('Your Answer') || undefined })
  })
  return questions
}

/** A date as YYYY-MM-DD, from an Excel date, its serial number or ISO text. Anything else is too ambiguous to guess. */
function planDate(value: string): string | undefined {
  const serial = Number(value)
  // Excel counts days from 1899-12-30; the range keeps out stray numbers.
  if (serial > 30000 && serial < 80000) return new Date(Date.UTC(1899, 11, 30) + serial * 86_400_000).toISOString().slice(0, 10)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return undefined
  const date = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value) ? value : undefined
}

function parsePlan(wb: Workbook, problems: ParsedWorkbook['problems']): ParsedWorkbook['plan'] {
  const plan: ParsedWorkbook['plan'] = {}
  const sheet = wb.getWorksheet('Plan')
  if (!sheet) return plan
  sheet.eachRow((row, n) => {
    const entry = PLAN_ROWS.find(([label]) => label === cellText(row.getCell(1).value))
    const value = cellText(row.getCell(2).value)
    if (!entry || !value) return
    if (entry[1] !== 'startDate' && entry[1] !== 'dueDate') {
      plan[entry[1]] = value
      return
    }
    const date = planDate(value)
    if (date) plan[entry[1]] = date
    else problems.push({ sheet: sheet.name, row: n, message: `${entry[0]} "${value}" is not a date, left unchanged. Use YYYY-MM-DD.` })
  })
  if (plan.startDate && plan.dueDate && plan.dueDate < plan.startDate) {
    problems.push({ sheet: sheet.name, row: 1, message: 'Due Date is before Start Date, so both were left unchanged.' })
    delete plan.startDate
    delete plan.dueDate
  }
  return plan
}

/** Reads a workbook into plain data. Throws only when the file is unusable; row problems are listed in `problems`. */
export async function parseTestWorkbook(file: ArrayBuffer): Promise<ParsedWorkbook> {
  const wb = await newWorkbook()
  try {
    await wb.xlsx.load(file as Parameters<typeof wb.xlsx.load>[0])
  } catch {
    throw new Error('This file could not be read as an Excel workbook. Save it as .xlsx and try again.')
  }
  const casesSheet = wb.worksheets.find((ws) => headers(ws).has('test case title'))
  if (!casesSheet) throw new Error('No test cases found: the workbook needs a sheet with a "Test Case Title" header in row 1.')

  const problems: ParsedWorkbook['problems'] = []
  return {
    title: cellText(wb.getWorksheet('README')?.getCell('A1').value ?? null) || undefined,
    plan: parsePlan(wb, problems),
    suites: parseSuites(wb, casesSheet),
    cases: parseCases(casesSheet, problems),
    questions: parseQuestions(wb),
    problems,
  }
}

// ---------------------------------------------------------------- writing

const NAVY = 'FF1F3864'
const GREY = 'FF7F7F7F'
const YELLOW = 'FFFFF2CC'
const LIGHT_GREY = 'FFF2F2F2'
const FONT = { name: 'Arial', size: 10 }
/** Rows below the data that keep the dropdowns, for cases added in Excel. */
const SPARE_ROWS = 100

interface Column {
  header: string
  width: number
  /** Shown for information; import ignores it. */
  readOnly?: boolean
}

function solid(argb: string): Cell['fill'] {
  return { type: 'pattern', pattern: 'solid', fgColor: { argb } }
}

function addSheet(wb: Workbook, name: string, columns: Column[]): Worksheet {
  const ws = wb.addWorksheet(name, { views: [{ state: 'frozen', ySplit: 1 }] })
  ws.columns = columns.map((c) => ({ width: c.width }))
  columns.forEach((c, i) => {
    const cell = ws.getRow(1).getCell(i + 1)
    cell.value = c.header
    cell.font = { ...FONT, bold: true, color: { argb: 'FFFFFFFF' } }
    cell.fill = solid(c.readOnly ? GREY : NAVY)
    cell.alignment = { wrapText: true, vertical: 'middle' }
  })
  return ws
}

function styleBody(ws: Worksheet, columns: Column[]): void {
  ws.eachRow((row, n) => {
    if (n === 1) return
    columns.forEach((c, i) => {
      const cell = row.getCell(i + 1)
      cell.font = { ...FONT, ...cell.font }
      cell.alignment = { wrapText: true, vertical: 'top' }
      if (c.readOnly) cell.fill = solid(LIGHT_GREY)
    })
  })
}

/**
 * Set as one range, not cell by cell: ExcelJS merges per-cell validations into overlapping ranges
 * (it sorts K10 before K2), and Excel may then offer to "repair" the file.
 */
function dropdown(ws: Worksheet, column: number, options: string[], lastRow: number): void {
  const letter = ws.getColumn(column).letter
  const { dataValidations } = ws as unknown as { dataValidations: { add(address: string, validation: DataValidation): void } }
  dataValidations.add(`${letter}2:${letter}${lastRow}`, { type: 'list', allowBlank: true, formulae: [`"${options.join(',')}"`] })
}

const CASE_COLUMNS: Column[] = [
  { header: 'Case ID', width: 13 },
  { header: 'Suite ID', width: 9 },
  { header: 'Suite Name', width: 28 },
  { header: 'Test Case Title', width: 36 },
  { header: 'Objective', width: 36 },
  { header: 'Preconditions', width: 30 },
  { header: 'Test Steps', width: 44 },
  { header: 'Expected Result', width: 44 },
  { header: 'Test Parameter', width: 16 },
  { header: 'Parameter Value', width: 16 },
  { header: 'Test Type', width: 10 },
  { header: 'Test Equipment', width: 28 },
  { header: 'Interface', width: 10 },
  { header: 'Standard / Reference', width: 28 },
  { header: 'Priority', width: 9 },
  { header: 'Automation Status', width: 13 },
  { header: 'Source', width: 26 },
  { header: 'Notes / Assumptions', width: 30 },
  { header: 'Regression', width: 10 },
  { header: 'Result', width: 9 },
  { header: 'Firmware', width: 12 },
  { header: 'Charger Model', width: 16 },
  { header: 'HW Revision', width: 10 },
  { header: 'Run Notes', width: 30 },
  { header: 'Run Date', width: 11, readOnly: true },
  { header: 'Issue', width: 9, readOnly: true },
  { header: 'Last Edited', width: 11, readOnly: true },
]

function addCasesSheet(wb: Workbook, data: WorkbookExport): Worksheet {
  const ws = addSheet(wb, CASES_SHEET, CASE_COLUMNS)
  const col = (header: string) => CASE_COLUMNS.findIndex((c) => c.header === header) + 1
  for (const { suite, rows } of data.suites) {
    for (const { testCase: c, latest, issueKey } of rows) {
      const run = latest?.executedAt ? latest : undefined
      const row = ws.addRow([
        c.key,
        suite.key,
        suite.name,
        c.title,
        c.objective,
        c.preconditions.join('; '),
        c.steps.map((s, i) => `${i + 1}. ${s}`).join('\n'),
        c.expected,
        c.testParameter,
        c.parameterValue,
        c.testType && TEST_TYPE_LABEL[c.testType],
        c.testEquipment,
        c.testInterface,
        c.standard,
        PRIORITY_LABEL[c.priority],
        c.automationStatus && AUTOMATION_LABEL[c.automationStatus],
        c.source,
        c.notes,
        c.regression ? 'Yes' : 'No',
        run && run.result !== 'not_executed' ? RESULT_LABEL[run.result] : undefined,
        run?.firmwareVersion,
        run?.chargerModel,
        run?.hwRevision,
        run?.notes,
        run?.executedAt && toDateInput(run.executedAt),
        issueKey,
        c.updatedAt !== c.createdAt ? toDateInput(c.updatedAt) : undefined,
      ])
      if (c.parameterToConfirm) row.getCell(col('Parameter Value')).fill = solid(YELLOW)
      if (c.notesToConfirm) row.getCell(col('Notes / Assumptions')).fill = solid(YELLOW)
    }
  }
  styleBody(ws, CASE_COLUMNS)
  ws.autoFilter = { from: { row: 1, column: 1 }, to: { row: ws.rowCount, column: CASE_COLUMNS.length } }
  const lastRow = ws.rowCount + SPARE_ROWS
  dropdown(ws, col('Test Type'), Object.values(TEST_TYPE_LABEL), lastRow)
  dropdown(ws, col('Priority'), Object.values(PRIORITY_LABEL), lastRow)
  dropdown(ws, col('Automation Status'), Object.values(AUTOMATION_LABEL), lastRow)
  dropdown(ws, col('Regression'), ['Yes', 'No'], lastRow)
  dropdown(ws, col('Result'), Object.values(RESULT_LABEL), lastRow)
  return ws
}

const SUITE_COLUMNS: Column[] = [
  { header: 'Suite ID', width: 9 },
  { header: 'Suite Name', width: 34 },
  { header: 'Description', width: 60 },
  { header: 'Standard / Reference', width: 34 },
  { header: 'Source', width: 12 },
  { header: 'Total Cases', width: 11, readOnly: true },
  { header: 'HIL', width: 8, readOnly: true },
  { header: 'Software', width: 10, readOnly: true },
  { header: 'Lab', width: 8, readOnly: true },
]

function addSuitesSheet(wb: Workbook, data: WorkbookExport): void {
  const ws = addSheet(wb, 'Suites', SUITE_COLUMNS)
  const typeCount = (rows: WorkbookExport['suites'][number]['rows'], type: TestType) => rows.filter((r) => r.testCase.testType === type).length
  const testTypeColumn = ws.getColumn(CASE_COLUMNS.findIndex((c) => c.header === 'Test Type') + 1).letter
  data.suites.forEach(({ suite, rows }, i) => {
    const n = i + 2
    const count = (type: TestType) => ({
      formula: `COUNTIFS('${CASES_SHEET}'!$B:$B,A${n},'${CASES_SHEET}'!$${testTypeColumn}:$${testTypeColumn},"${TEST_TYPE_LABEL[type]}")`,
      result: typeCount(rows, type),
    })
    ws.addRow([suite.key, suite.name, suite.description, suite.standard, suite.source, { formula: `COUNTIF('${CASES_SHEET}'!$B:$B,A${n})`, result: rows.length }, count('hil'), count('software'), count('lab')])
  })
  const last = data.suites.length + 1
  const all = data.suites.flatMap((s) => s.rows)
  const total = (letter: string, result: number) => ({ formula: `SUM(${letter}2:${letter}${last})`, result })
  ws.addRow([null, null, null, null, 'Total', total('F', all.length), total('G', typeCount(all, 'hil')), total('H', typeCount(all, 'software')), total('I', typeCount(all, 'lab'))])
  styleBody(ws, SUITE_COLUMNS)
  ws.getRow(ws.rowCount).font = { ...FONT, bold: true }
}

const QUESTION_COLUMNS: Column[] = [
  { header: '#', width: 5 },
  { header: 'Related', width: 20 },
  { header: 'Question', width: 80 },
  { header: 'Your Answer', width: 40 },
]

function addQuestionsSheet(wb: Workbook, plan: TestPlan): void {
  const ws = addSheet(wb, 'Open Questions', QUESTION_COLUMNS)
  for (const q of plan.questions ?? []) ws.addRow([q.number, q.related, q.question, q.answer])
  styleBody(ws, QUESTION_COLUMNS)
}

function addPlanSheet(wb: Workbook, plan: TestPlan): void {
  const columns: Column[] = [
    { header: 'Field', width: 18 },
    { header: 'Value', width: 50 },
  ]
  const ws = addSheet(wb, 'Plan', columns)
  for (const [label, field] of PLAN_ROWS) {
    ws.addRow([label, field === 'startDate' || field === 'dueDate' ? toDateInput(plan[field]) : plan[field]])
  }
  ws.addRow(['Status (read-only)', plan.status])
  styleBody(ws, columns)
}

function addReadme(wb: Workbook, plan: TestPlan): void {
  const ws = wb.addWorksheet('README')
  ws.getColumn(1).width = 120
  const lines = [
    `${plan.key}: ${plan.name}`,
    `Exported from Rootline on ${toDateInput(new Date().toISOString())}. Edit it, then use Import from Excel in Validation to bring the changes back.`,
    '',
    'Sheets',
    'Plan – release, firmware and dates. Keep Plan Key: it is how the import finds this plan.',
    'Suites – one row per suite. Rename a suite here. Grey columns are counts.',
    'Test Cases – one row per case. Add a row to add a case; leave Case ID blank to get the next ID in its suite.',
    'Open Questions – type answers in Your Answer.',
    '',
    'How the import treats your edits',
    'Cases are matched by Case ID. You see what will change before anything is saved.',
    'Removing a row does not delete the case. Delete cases in Rootline.',
    'Grey columns (Run Date, Issue, Last Edited, counts) are for information and are ignored.',
    'Last Edited is filled for cases changed since they were created; filter on it to see what was edited.',
    '',
    'Recording results',
    'Result, Firmware, Charger Model, HW Revision and Run Notes show the latest run. Change them, or fill them in for a case not yet run, to record a new run.',
    'Firmware, Charger Model and HW Revision are required with a result. Results are recorded only while the plan is active.',
    'A failure recorded this way does not raise an issue: open the case in Rootline to raise one.',
    '',
    'Conventions',
    'Test Type: HIL = automatable on the fixture; Software = automatable without fixture HW (OCPP, app, cloud); Lab = type/certification or manual lab test.',
    'Yellow Parameter Value = take the limit from your product spec or the referenced standard before automating. Yellow note = an assumption to confirm.',
    'To flag or clear one, set or remove the yellow fill on the cell.',
  ]
  lines.forEach((line, i) => {
    const cell = ws.getCell(i + 1, 1)
    cell.value = line
    cell.font = { ...FONT, bold: i === 0 || ['Sheets', 'How the import treats your edits', 'Recording results', 'Conventions'].includes(line) }
    cell.alignment = { wrapText: true, vertical: 'top' }
  })
}

/** One plan as a workbook, in the layout `parseTestWorkbook` reads back. */
export async function buildTestWorkbook(data: WorkbookExport): Promise<ArrayBuffer> {
  const wb = await newWorkbook()
  addReadme(wb, data.plan)
  addPlanSheet(wb, data.plan)
  addSuitesSheet(wb, data)
  addCasesSheet(wb, data)
  addQuestionsSheet(wb, data.plan)
  const out = await wb.xlsx.writeBuffer()
  return Uint8Array.from(out as unknown as ArrayLike<number>).buffer
}
