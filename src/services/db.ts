/**
 * The in-memory record store. The ONLY module that imports seed data from src/data.
 * Services read and mutate these collections. Records are kept on disk on this PC through the
 * Rootline agent ({dataRoot}\\portal\\db.json, decision D3): storeSync.ts loads them at start-up and
 * saves after every batch of changes. Swapping to a team API means replacing storeSync, not the
 * services or components.
 */
import {
  activityEvents,
  automationScripts,
  builtInTools,
  fieldCases,
  issues,
  knowledgeEntries,
  productionCases,
  retiredBuiltInToolIds,
  tasks,
  testCases,
  testExecutions,
  testPlans,
  testSuites,
  tools,
} from '@/data/seed'
import type { ActivityEvent, EntityRef, ParsedWorkbook } from '@/types'
import { readStoredJson, readStoredText, writeStored } from '@/lib/storage'
import { STORAGE_KEYS } from '@/config'

function seedStore() {
  return structuredClone({
    tasks,
    issues,
    testPlans,
    testSuites,
    testCases,
    testExecutions,
    fieldCases,
    productionCases,
    knowledge: knowledgeEntries,
    tools,
    automationScripts,
    activity: activityEvents,
  })
}

export type Store = ReturnType<typeof seedStore>
export const STORE_KEYS = Object.keys(seedStore()) as (keyof Store)[]

/** Loose shape check for stored or imported data: an object whose known keys are arrays. */
export function isStore(value: unknown): value is Partial<Store> {
  if (!value || typeof value !== 'object') return false
  const obj = value as Record<string, unknown>
  return STORE_KEYS.some((k) => Array.isArray(obj[k])) && STORE_KEYS.every((k) => obj[k] === undefined || Array.isArray(obj[k]))
}

/** A fresh store: the seed data (empty unless seed.ts adds records). */
export function emptyStore(): Store {
  return seedStore()
}

let changedBuiltIns = false

/** Built-in tools the user deleted: they are not added back (also after erase or restore). */
const REMOVED_TOOLS_KEY = STORAGE_KEYS.builtInToolsRemoved
/** A fixed http://127.0.0.1:<port> or a Test_Automation\<tool>\logs-style path: an old built-in usage text. */
const STALE_BUILT_IN_TEXT = /127\.0\.0\.1:\d|Test_Automation\\/
/** Built-ins whose `hidden: true` default was already applied once, so showing them again sticks. */
const HIDDEN_APPLIED_KEY = STORAGE_KEYS.builtInToolsHiddenApplied

const isIdList = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === 'string')
const readIds = (key: string) => readStoredJson(key, isIdList, [])

export function isBuiltInTool(id: string): boolean {
  return builtInTools.some((b) => b.id === id)
}

/** Keeps a deleted built-in tool from coming back. */
export function forgetBuiltInTool(id: string): void {
  if (!isBuiltInTool(id)) return
  writeStored(REMOVED_TOOLS_KEY, JSON.stringify([...new Set([...readIds(REMOVED_TOOLS_KEY), id])]))
}

/** Names of deleted built-in tools that can be brought back. */
export function removedBuiltInTools(): string[] {
  const removed = readIds(REMOVED_TOOLS_KEY)
  return builtInTools.filter((b) => removed.includes(b.id) && !db.tools.some((t) => t.id === b.id)).map((b) => b.name)
}

/** Adds the deleted built-in tools back; returns their names. */
export function restoreBuiltInTools(): string[] {
  const names = removedBuiltInTools()
  writeStored(REMOVED_TOOLS_KEY, '[]')
  ensureBuiltIns(db)
  return names
}

/**
 * Adds any built-in tool the store is missing, unless the user deleted it. A saved copy keeps the
 * user's edits, except its launcher and location, which always follow the project folder so a stale
 * path can't break Launch.
 */
function ensureBuiltIns(store: Store): Store {
  changedBuiltIns = false
  const retired = new Set(retiredBuiltInToolIds)
  if (store.tools.some((t) => retired.has(t.id))) {
    store.tools = store.tools.filter((t) => !retired.has(t.id))
    for (const records of Object.values(store) as { links?: EntityRef[] }[][]) {
      for (const r of records) if (r.links) r.links = r.links.filter((l) => !(l.type === 'tool' && retired.has(l.id)))
    }
    changedBuiltIns = true
  }
  const removed = readIds(REMOVED_TOOLS_KEY)
  const hiddenApplied = readIds(HIDDEN_APPLIED_KEY)
  for (const b of builtInTools) {
    if (removed.includes(b.id)) continue
    const saved = store.tools.find((t) => t.id === b.id)
    if (b.hidden && !hiddenApplied.includes(b.id)) {
      if (saved) saved.hidden = true
      hiddenApplied.push(b.id)
      writeStored(HIDDEN_APPLIED_KEY, JSON.stringify(hiddenApplied))
      changedBuiltIns = true
    }
    if (!saved) {
      store.tools.push(structuredClone(b))
      changedBuiltIns = true
    } else if (saved.launcher !== b.launcher || saved.location !== b.location) {
      Object.assign(saved, { launcher: b.launcher, location: b.location })
      changedBuiltIns = true
    }
    // Older built-in texts named fixed ports and program-folder log paths; ports now come
    // from config.json and files are in the data folder (B9-002). Text the user wrote stays.
    if (saved && saved.usage !== b.usage && STALE_BUILT_IN_TEXT.test(saved.usage ?? '')) {
      saved.usage = b.usage
      changedBuiltIns = true
    }
  }
  return store
}

export const db: Store = ensureBuiltIns(seedStore())

// ------------------------------------------------------------------ saving and the write gate

/** Why changes are refused right now (read-only, not saved, conflict, viewer), or null. */
export interface WriteBlock {
  message: string
  fix: string
}

/** A change was refused: nothing was changed (the store was rolled back). */
export class WriteBlockedError extends Error {
  readonly fix: string
  constructor(block: WriteBlock) {
    super(block.message)
    this.name = 'WriteBlockedError'
    this.fix = block.fix
  }
}

let writeGate: () => WriteBlock | null = () => null
let onBatch: (json: string) => void = () => {}
/** The store as of the last accepted batch of changes: what a refused change rolls back to. */
let accepted = JSON.stringify(db)
let saveTimer: ReturnType<typeof setTimeout> | undefined

/** storeSync installs the gate (is writing allowed?) and the handler that saves each batch. */
export function configureSaving(gate: () => WriteBlock | null, batch: (json: string) => void): void {
  writeGate = gate
  onBatch = batch
}

/** Refuses the change if writes are blocked, putting the store back as it was. */
export function assertWritable(): void {
  const block = writeGate()
  if (!block) return
  clearTimeout(saveTimer)
  loadInto(JSON.parse(accepted) as Partial<Store>)
  throw new WriteBlockedError(block)
}

/** Hand the store to storeSync after the current batch of synchronous changes. */
export function persist(): void {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    accepted = JSON.stringify(db)
    onBatch(accepted)
  }, 0)
}

/** Replace every collection with `next` (no save, no gate): used when records are loaded. */
export function loadInto(next: Partial<Store>): boolean {
  Object.assign(db, seedStore(), next)
  ensureBuiltIns(db)
  idSeq = maxIdSuffix()
  normalizeLinks()
  accepted = JSON.stringify(db)
  return changedBuiltIns
}

/** Replace every collection (import / erase) and save, keeping the same `db` object other modules hold. */
export function replaceStore(next: Partial<Store>): void {
  assertWritable()
  loadInto(next)
  persist()
}

const BUNDLED_WORKBOOK_KEY = STORAGE_KEYS.bundledWorkbook

export const BUNDLED_WORKBOOK_FILE = 'AC_EV_Charger_Test_Suites_Complete.xlsx'

let bundledWorkbook: Promise<ParsedWorkbook> | null = null

/**
 * Whether the test library shipped with the app still has to be added: not if this browser added
 * it before, or if the records on disk show it was imported (from any browser on this PC).
 * Deleting it keeps it gone.
 */
export function bundledWorkbookPending(): boolean {
  return !readStoredText(BUNDLED_WORKBOOK_KEY) && !db.activity.some((a) => a.summary.startsWith(`Imported ${BUNDLED_WORKBOOK_FILE}`))
}

export function markBundledWorkbookAdded(): void {
  writeStored(BUNDLED_WORKBOOK_KEY, '1')
}

/** Fetched the first time it is needed, then kept in memory. A failed fetch is tried again next time. */
export function loadBundledWorkbook(): Promise<ParsedWorkbook> {
  // Served from public/data (npm run gen:workbook), not in the bundle (B10-003). No Vite env in
  // scripts run with tsx, hence the fallback.
  const url = `${import.meta.env?.BASE_URL ?? '/'}data/ac-charger-workbook.json`
  bundledWorkbook ??= fetch(url)
    .then(async (res) => {
      if (!res.ok) throw new Error(`The test library could not be loaded (HTTP ${res.status}).`)
      return (await res.json()) as ParsedWorkbook
    })
    .catch((err: unknown) => {
      bundledWorkbook = null
      throw err
    })
  return bundledWorkbook
}

const USER_KEY = STORAGE_KEYS.user

/** Not connected to the agent: nobody can be named, and no writes happen anyway. */
export const UNKNOWN_USER = 'unknown (read-only)'

/**
 * The Windows user the agent runs as (`DOMAIN\\user`, from /v1/whoami): the actor on every activity
 * event and the author of new records [A2-002]. Set by storeSync before the app renders.
 */
export let CURRENT_USER = UNKNOWN_USER

export function setCurrentUser(windowsUser: string | null): void {
  CURRENT_USER = windowsUser || UNKNOWN_USER
}

/** The name shown in the user menu. Defaults to the Windows user; never used as the actor. */
export function displayName(): string {
  return readStoredText(USER_KEY) || CURRENT_USER
}

export function saveUser(name: string): void {
  writeStored(USER_KEY, name)
}

const LATENCY_MS = 80

/** Simulates a network round-trip and returns a copy so callers can't mutate the store. */
export function respond<T>(value: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(structuredClone(value)), LATENCY_MS))
}

export class NotFoundError extends Error {
  constructor(entity: string, id: string) {
    super(`${entity} not found: ${id}`)
    this.name = 'NotFoundError'
  }
}

export function findOrThrow<T extends { id: string }>(items: T[], id: string, entity: string): T {
  const item = items.find((i) => i.id === id)
  if (!item) throw new NotFoundError(entity, id)
  return item
}

/** Highest numeric id suffix anywhere in the store (including nested ids), so ids stay unique across reloads. */
function maxIdSuffix(): number {
  let max = 1000
  for (const m of JSON.stringify(db).matchAll(/"id":"[a-z-]+?-(\d+)"/g)) max = Math.max(max, Number(m[1]))
  return max
}

let idSeq = maxIdSuffix()
export function nextId(prefix: string): string {
  idSeq += 1
  return `${prefix}-${idSeq}`
}

/** Next human key, e.g. nextKey(['ISS-3'], 'ISS') → 'ISS-4'; starts at 1 for an empty collection. */
export function nextKey(existing: string[], prefix: string, pad = 0): string {
  const max = existing.reduce((m, k) => Math.max(m, Number(k.split('-')[1]) || 0), 0)
  return `${prefix}-${String(max + 1).padStart(pad, '0')}`
}

export function nowIso(): string {
  return new Date().toISOString()
}

/** Every mutation records a timeline event. */
export function recordActivity(entity: EntityRef, event: Omit<ActivityEvent, 'id' | 'at' | 'actor' | 'entity'>): ActivityEvent {
  assertWritable()
  const entry: ActivityEvent = { id: nextId('act'), at: nowIso(), actor: CURRENT_USER, entity, ...event }
  db.activity.push(entry)
  // Every mutation records activity, so this is the single save point.
  persist()
  return entry
}

/** The stored record a ref points to (any type), if it exists. */
export function findRecord(ref: EntityRef): { id: string; links: EntityRef[]; updatedAt: string } | undefined {
  const collections: Record<EntityRef['type'], { id: string; links: EntityRef[]; updatedAt: string }[]> = {
    task: db.tasks,
    issue: db.issues,
    test_plan: db.testPlans,
    test_suite: db.testSuites,
    test_case: db.testCases,
    test_execution: db.testExecutions,
    field_case: db.fieldCases,
    production_case: db.productionCases,
    knowledge: db.knowledge,
    tool: db.tools,
    automation_script: db.automationScripts,
  }
  return collections[ref.type].find((r) => r.id === ref.id)
}

/** Links are bidirectional: when `source` links to `targets`, each target gets a link back. */
export function addBacklinks(source: EntityRef, targets: EntityRef[]): void {
  for (const t of targets) {
    const record = findRecord(t)
    if (record && !record.links.some((l) => l.type === source.type && l.id === source.id)) record.links.push(source)
  }
}

/** Every collection of linkable records, with the entity type of its items. */
export function recordCollections(): [EntityRef['type'], { id: string; links: EntityRef[]; updatedAt: string }[]][] {
  return [
    ['task', db.tasks],
    ['issue', db.issues],
    ['test_plan', db.testPlans],
    ['test_suite', db.testSuites],
    ['test_case', db.testCases],
    ['test_execution', db.testExecutions],
    ['field_case', db.fieldCases],
    ['production_case', db.productionCases],
    ['knowledge', db.knowledge],
    ['tool', db.tools],
    ['automation_script', db.automationScripts],
  ]
}

/** Make links bidirectional at load, and link executions to the issues they raised. */
function normalizeLinks(): void {
  for (const e of db.testExecutions) {
    if (e.issueId && !e.links.some((l) => l.type === 'issue' && l.id === e.issueId)) e.links.push({ type: 'issue', id: e.issueId })
    if (!e.links.some((l) => l.type === 'test_case' && l.id === e.caseId)) e.links.push({ type: 'test_case', id: e.caseId })
  }
  for (const [type, items] of recordCollections()) for (const r of items) addBacklinks({ type, id: r.id }, [...r.links])
}
normalizeLinks()

export interface Page<T> {
  items: T[]
  total: number
}

export interface PageQuery {
  offset?: number
  limit?: number
}

export function paginate<T>(items: T[], { offset = 0, limit }: PageQuery = {}): Page<T> {
  return { items: limit === undefined ? items.slice(offset) : items.slice(offset, offset + limit), total: items.length }
}

export function matchesText(query: string | undefined, ...fields: (string | undefined)[]): boolean {
  if (!query) return true
  const q = query.trim().toLowerCase()
  return fields.some((f) => f?.toLowerCase().includes(q))
}
