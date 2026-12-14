/**
 * Regenerates public/data/ac-charger-workbook.json from the workbook in the project folder.
 * Run after changing the shipped test library: npm run gen:workbook
 * The portal fetches it only when it adds the library to the records (B10-003), so it is not in
 * the JavaScript bundle.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { parseTestWorkbook } from '../src/services/testWorkbook'

const file = readFileSync('AC_EV_Charger_Test_Suites_Complete.xlsx')
const workbook = await parseTestWorkbook(file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength) as ArrayBuffer)
if (workbook.problems.length) throw new Error(`Fix the workbook first:\n${workbook.problems.map((p) => `${p.sheet} row ${p.row}: ${p.message}`).join('\n')}`)

mkdirSync('public/data', { recursive: true })
writeFileSync('public/data/ac-charger-workbook.json', JSON.stringify(workbook))
console.log(`${workbook.suites.length} suites, ${workbook.cases.length} cases, ${workbook.questions.length} questions`)
