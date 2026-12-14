/**
 * Local data store. The ONLY module that imports seed data from src/data.
 * Services read and mutate these collections; every change is saved to browser storage, so work
 * survives reloads. Swapping to a real API means replacing the services, not the components.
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
import { acChargerWorkbook } from '@/data/acChargerWorkbook'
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

const STORAGE_KEY = STORAGE_KEYS.db
const hasStorage = (() => {
  try {
    return typeof localStorage !== 'undefined'
  } catch {
    return false
  }
})()

/** Loose shape check for stored or imported data: an object whose known keys are arrays. */
export function isStore(value: unknown): value is Partial<Store> {
  if (!value || typeof value !== 'object') return false
  const obj = value as Record<string, unknown>
  return STORE_KEYS.some((k) => Array.isArray(obj[k])) && STORE_KEYS.every((k) => obj[k] === undefined || Array.isArray(obj[k]))
}

function loadStore(): Store {
  const seed = seedStore()
  if (!hasStorage) return seed
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    return isStore(parsed) ? { ...seed, ...parsed } : seed
  } catch {
    return seed
  }
}

let changedBuiltIns = false

/** Built-in tools the user deleted: they are not added back (also after erase or restore). */
const REMOVED_TOOLS_KEY = STORAGE_KEYS.builtInToolsRemoved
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
  }
  return store
}

export const db: Store = ensureBuiltIns(loadStore())

let saveTimer: ReturnType<typeof setTimeout> | undefined

/** Save the whole store after the current batch of synchronous changes. */
export function persist(): void {
  if (!hasStorage) return
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => writeStored(STORAGE_KEY, JSON.stringify(db)), 0)
}

// Save at once if built-ins were added to or corrected in saved data.
if (changedBuiltIns) persist()

/** Replace every collection (import / erase), keeping the same `db` object other modules hold. */
export function replaceStore(next: Partial<Store>): void {
  Object.assign(db, seedStore(), next)
  ensureBuiltIns(db)
  idSeq = maxIdSuffix()
  if (hasStorage) writeStored(STORAGE_KEY, JSON.stringify(db))
}

const BUNDLED_WORKBOOK_KEY = STORAGE_KEYS.bundledWorkbook

/** The test library shipped with the app, the first time this browser asks. Deleting it or erasing all data keeps it gone. */
export function takeBundledWorkbook(): ParsedWorkbook | undefined {
  if (readStoredText(BUNDLED_WORKBOOK_KEY)) return undefined
  writeStored(BUNDLED_WORKBOOK_KEY, '1')
  return acChargerWorkbook
}

declare const __OS_USER__: string | undefined // from vite.config.ts; undefined outside Vite (scripts)
const USER_KEY = STORAGE_KEYS.user

/** The name on new records: saved name, else whoever made the existing records, else the Windows login. */
function loadUser(): string {
  const name = readStoredText(USER_KEY) || db.activity.at(-1)?.actor || (typeof __OS_USER__ === 'string' && __OS_USER__) || 'Engineer'
  writeStored(USER_KEY, name)
  return name
}

export const CURRENT_USER = loadUser()

/** Used for new records after the page reloads; existing records keep the name they were made with. */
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

/** Make fixture links bidirectional once at load, and link executions to the issues they raised. */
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
