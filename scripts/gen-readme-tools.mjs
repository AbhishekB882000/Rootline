// Regenerates the tool table in the root README.md from Test_Automation/tools.json (B10-004),
// between <!-- tools:start --> and <!-- tools:end -->.
//   node scripts/gen-readme-tools.mjs          write README.md
//   node scripts/gen-readme-tools.mjs --check  exit 1 if README.md is out of date (CI)
import { readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const readmePath = path.join(root, 'README.md')
const START = '<!-- tools:start -->'
const END = '<!-- tools:end -->'
const KIND = { gui: 'Window', web: 'Browser page', console: 'Console' }

/** A markdown link to a path that may contain spaces. */
function link(text, target) {
  return /\s/.test(target) ? `[${text}](<${target}>)` : `[${text}](${target})`
}

export function toolsTable(manifest) {
  const rows = manifest.tools.map((t) => {
    const docs = `Test_Automation/${t.docs}`
    return `| ${link(t.name, docs)} | ${KIND[t.kind] ?? t.kind} | ${t.requires ?? ''} |`
  })
  return [
    START,
    '<!-- Generated from Test_Automation/tools.json by scripts/gen-readme-tools.mjs. Do not edit by hand. -->',
    '',
    `${manifest.tools.length} test tools launch from the portal (**Test Automation**). Each needs Python 3.12; the first launch sets it up.`,
    '',
    '| Tool | Opens as | Also needs |',
    '|---|---|---|',
    ...rows,
    END,
  ].join('\n')
}

export function render(readme, manifest) {
  const a = readme.indexOf(START)
  const b = readme.indexOf(END)
  if (a < 0 || b < a) throw new Error(`README.md has no ${START} … ${END} block`)
  return readme.slice(0, a) + toolsTable(manifest) + readme.slice(b + END.length)
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (isMain) {
  const manifest = JSON.parse(readFileSync(path.join(root, 'Test_Automation', 'tools.json'), 'utf8'))
  const readme = readFileSync(readmePath, 'utf8').replace(/\r\n/g, '\n')
  const next = render(readme, manifest)
  if (process.argv.includes('--check')) {
    if (next !== readme) {
      console.error('README.md tool table is out of date. Run: node scripts/gen-readme-tools.mjs')
      process.exit(1)
    }
    console.log('README.md tool table is up to date.')
  } else {
    writeFileSync(readmePath, next)
    console.log(`README.md: ${manifest.tools.length} tools`)
  }
}
