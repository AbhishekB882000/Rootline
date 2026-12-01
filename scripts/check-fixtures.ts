/**
 * Dev check: every EntityRef in the mock data resolves to a real record.
 * Run: npx tsx --tsconfig tsconfig.app.json scripts/check-fixtures.ts
 */
import { db } from '../src/services/db'
import { describe } from '../src/services/linksService'
import '../src/services/validationExcelService' // adds the bundled workbook, so it is checked too
import type { EntityRef } from '../src/types'

const problems: string[] = []
const check = (owner: string, ref: EntityRef | undefined) => {
  if (ref && !describe(ref)) problems.push(`${owner} → ${ref.type}:${ref.id}`)
}

const collections = [db.tasks, db.issues, db.testPlans, db.testSuites, db.testCases, db.testExecutions, db.fieldCases, db.productionCases, db.knowledge, db.tools, db.automationScripts]
for (const items of collections) for (const r of items) for (const l of r.links) check(r.id, l)
for (const e of db.activity) {
  check(e.id, e.entity)
  check(e.id, e.related)
}
for (const e of db.testExecutions) check(e.id, e.issueId ? { type: 'issue', id: e.issueId } : undefined)
for (const s of db.testSuites) for (const c of s.caseIds) check(s.id, { type: 'test_case', id: c })

if (problems.length) {
  console.error(`Dangling references (${problems.length}):\n` + problems.join('\n'))
  process.exit(1)
}
console.log('All fixture references resolve.')
