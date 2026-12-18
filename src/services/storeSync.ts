/**
 * Keeps the record store saved (D3, A5-001), in one of two places (RECORDS_MODE):
 *
 * - cloud (the hosted portal): the shared records, /api/v1/db behind the Cloudflare Access login.
 *   Signed in → load them; otherwise read-only on the last copy this browser saw. The agent on this
 *   PC is still used for tools, and only looked for once this browser has connected to one;
 * - agent (the local portal, `npm run dev`): agent connected and a data folder set → load
 *   {dataRoot}\portal\db.json; otherwise read-only on the last copy this browser saw (or the seed);
 *
 * - first time: offer to copy the records this browser kept before 1.0, or to merge them;
 * - saving: 500 ms after a change, PUT with If-Match; a conflict with another tab or the other
 *   portal is merged when the two touched different records, otherwise the user reloads;
 * - any failure: changes are refused (rolled back) and a banner says why. Nothing is lost silently.
 */
import { RECORDS_MODE, STORAGE_KEYS } from '@/config'
import { readStoredText, writeStored } from '@/lib/storage'
import type { ActivityEvent } from '@/types'
import {
  agentClient,
  AgentError,
  DbConflict,
  getToken,
  refreshLnaPermission,
  refusedMessage,
  type AgentState,
  type Role,
  type WhoAmI,
} from './agentClient'
import {
  configureSaving,
  CURRENT_USER,
  db,
  emptyStore,
  isStore,
  loadInto,
  nextId,
  nowIso,
  persist,
  setCurrentUser,
  STORE_KEYS,
  type Store,
  type WriteBlock,
} from './db'
import { applyBundledWorkbook } from './validationExcelService'
import { cloudClient } from './cloudClient'

/** Where the records are read and saved: the shared records online, or this PC through the agent. */
const backend = RECORDS_MODE === 'cloud' ? cloudClient : agentClient
export const CLOUD = RECORDS_MODE === 'cloud'

export type SyncMode = 'loading' | 'disk' | 'readonly' | 'choose' | 'corrupt'

export interface Migration {
  /** copy: no records on disk yet; merge: both have records. */
  kind: 'copy' | 'merge'
  count: number
}

export interface SyncState {
  mode: SyncMode
  agent: AgentState
  /** Why records are read-only (mode readonly / corrupt). */
  reason: string
  /** Who is changing records, and their role for them (cloud: the signed-in email; agent: the Windows user). */
  who: WhoAmI | null
  /** The Windows user on this PC and their role there (data folder, tools), from the agent. */
  pc: WhoAmI | null
  saving: boolean
  /** The last save failed: the NOT SAVED banner. */
  saveError: { message: string; fix: string } | null
  /** Another tab or the other portal changed the same records. */
  conflict: boolean
  migration: Migration | null
  /** Backups the agent listed for a damaged records file. */
  backups: string[]
}

const SAVE_DELAY_MS = 500
const CACHE_KEY = STORAGE_KEYS.dbCache
const LEGACY_KEY = STORAGE_KEYS.db

let state: SyncState = {
  mode: 'loading', agent: { kind: 'not_running' }, reason: '', who: null, pc: null, saving: false, saveError: null, conflict: false, migration: null, backups: [],
}
const listeners = new Set<() => void>()

function set(patch: Partial<SyncState>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

export function getSyncState(): SyncState {
  return state
}

export function subscribeSync(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Called after records change underneath the UI (load, merge, restore): main.tsx refetches. */
let onRecordsReplaced: () => void = () => {}
export function setOnRecordsReplaced(fn: () => void): void {
  onRecordsReplaced = fn
}

// ------------------------------------------------------------------ messages

export const NOT_RUNNING_MESSAGE = 'The Rootline Agent is not running on this PC. Click "Start agent" (or open Rootline Agent from the Start menu).'
export const BLOCKED_MESSAGE = "This browser blocked access to the agent on this PC. Use Chrome, Edge or Firefox and allow 'local network access' when asked."

export function agentStateMessage(a: AgentState): string {
  switch (a.kind) {
    case 'unchecked':
      return 'To launch tools on this PC, install the Rootline Agent, then click "Connect this PC".'
    case 'not_running':
      return NOT_RUNNING_MESSAGE
    case 'not_paired':
      return 'This browser is not connected to the agent on this PC. Click "Connect this PC" (Tools page or user menu).'
    case 'too_old':
      return `Update the Rootline agent (have v${a.have}, need ≥ v${a.need}).`
    case 'blocked':
      return BLOCKED_MESSAGE
    case 'refused':
      return refusedMessage(a.origin)
    case 'connected':
      if (!a.dataRootSet) return 'No data folder is set on this PC yet. Set it in Settings.'
      if (!a.dataRootOk) return 'The data folder on this PC can’t be used right now. See Settings.'
      return ''
  }
}

// ------------------------------------------------------------------ write gate

/** Who to ask about roles, in the words of where the records are kept. */
export const ASK_ADMIN = CLOUD ? 'Ask a Rootline admin (Settings → People and roles).' : 'Ask a Rootline admin on this PC (listed in roles.json).'

const ROLE_BLOCK: WriteBlock = { message: `You have the viewer role${CLOUD ? '' : ' on this PC'}, so you can’t change records.`, fix: ASK_ADMIN }

/** One line saying where records are kept, for banners and menus. */
export const RECORDS_WHERE = CLOUD ? 'records are shared online (Rootline sign-in)' : 'records are saved on this PC through the Rootline agent'

function block(): WriteBlock | null {
  switch (state.mode) {
    case 'loading':
      return { message: 'Records are still loading.', fix: 'Wait a moment and try again.' }
    case 'readonly':
      return { message: `Read-only: ${RECORDS_WHERE}. ${state.reason}`, fix: 'Fix that, then click Retry in the banner.' }
    case 'choose':
      return { message: 'Decide first what to do with the records found in this browser.', fix: 'Choose Copy or Skip in the dialog.' }
    case 'corrupt':
      return { message: 'The records file on this PC is damaged.', fix: 'Restore it from a backup first.' }
  }
  if (state.saveError) return { message: `NOT SAVED: ${state.saveError.message}`, fix: 'Fix the problem in the banner and click Retry, or export a backup now.' }
  if (state.conflict) return { message: 'This record was changed in another tab or window. Reload to see the latest.', fix: 'Reload the page.' }
  if (state.who?.role === 'viewer') return ROLE_BLOCK
  return null
}

export function role(): Role | null {
  return state.who?.role ?? null
}

// ------------------------------------------------------------------ saving

let etag: string | null = null
/** The records as last saved to (or loaded from) disk: the base for merging a conflict. */
let synced: Store | null = null
let latest: string | null = null
let timer: ReturnType<typeof setTimeout> | undefined
let inFlight: Promise<void> | null = null

function onBatch(json: string): void {
  if (state.mode !== 'disk') return
  latest = json
  clearTimeout(timer)
  timer = setTimeout(() => void flush(), SAVE_DELAY_MS)
}

/** Save now (the debounced save, or Retry in the NOT SAVED banner). */
export async function flush(): Promise<void> {
  if (inFlight) {
    await inFlight
    if (latest !== null) return flush()
    return
  }
  if (latest === null || state.mode !== 'disk' || state.conflict) return
  const text = latest
  latest = null
  set({ saving: true })
  inFlight = (async () => {
    try {
      etag = await backend.putDb(text, etag ?? '*')
      synced = JSON.parse(text) as Store
      writeStored(CACHE_KEY, text)
      set({ saveError: null })
    } catch (err) {
      if (err instanceof DbConflict) {
        await resolveConflict(text)
      } else {
        latest ??= text // keep it for Retry
        const e = err instanceof AgentError ? err : null
        const fallback = CLOUD ? 'Check the internet connection, then click Retry.' : 'Check that the Rootline agent is running and the data folder is reachable, then click Retry.'
        set({ saveError: { message: e?.message ?? (err as Error).message, fix: e?.fix || fallback } })
      }
    }
  })()
  try {
    await inFlight
  } finally {
    inFlight = null
    set({ saving: false })
  }
  if (latest !== null && !state.saveError && !state.conflict) await flush()
}

/** Changes that are not saved yet: waiting for the save delay, being saved, or refused (NOT SAVED). */
export function hasUnsavedChanges(): boolean {
  return state.mode === 'disk' && (latest !== null || inFlight !== null)
}

/** Save at once instead of after the delay (the tab is being hidden or closed). */
export function saveNow(): void {
  if (latest === null || inFlight || state.saveError || state.conflict) return
  clearTimeout(timer)
  void flush()
}

/**
 * Leaving or reloading the page while a save is pending would lose that change: start the save now
 * and ask the browser to confirm leaving. The records can be megabytes, too large to send while the
 * page unloads, so the prompt is what keeps the change; Cancel lets the save finish.
 */
export function onBeforeUnload(event: Pick<BeforeUnloadEvent, 'preventDefault' | 'returnValue'>): void {
  if (!hasUnsavedChanges()) return
  saveNow()
  event.preventDefault()
  event.returnValue = '' // older browsers show the prompt only when this is set
}

type Rec = { id: string }
const COLLECTIONS = STORE_KEYS.filter((k) => k !== 'activity')

/** `key:id` of every record that differs between two stores (added, removed or changed). */
export function changedRecords(base: Partial<Store>, next: Partial<Store>): Set<string> {
  const out = new Set<string>()
  for (const k of COLLECTIONS) {
    const a = new Map(((base[k] ?? []) as Rec[]).map((r) => [r.id, JSON.stringify(r)]))
    const b = new Map(((next[k] ?? []) as Rec[]).map((r) => [r.id, JSON.stringify(r)]))
    for (const [id, v] of b) if (a.get(id) !== v) out.add(`${k}:${id}`)
    for (const id of a.keys()) if (!b.has(id)) out.add(`${k}:${id}`)
  }
  return out
}

/** `disk` with this tab's changes (`changed`, taken from `local`) applied; activity is a union by id. */
export function applyChanges(disk: Partial<Store>, local: Partial<Store>, changed: Set<string>): Store {
  const out = { ...emptyStore(), ...structuredClone(disk) } as Store
  for (const key of changed) {
    const [k, id] = key.split(/:(.*)/s) as [keyof Store, string]
    const list = out[k] as Rec[]
    const mine = ((local[k] ?? []) as Rec[]).find((r) => r.id === id)
    const i = list.findIndex((r) => r.id === id)
    if (mine && i >= 0) list[i] = structuredClone(mine)
    else if (mine) list.push(structuredClone(mine))
    else if (i >= 0) list.splice(i, 1)
  }
  const acts = new Map<string, ActivityEvent>()
  for (const e of [...(disk.activity ?? []), ...(local.activity ?? [])]) acts.set(e.id, e)
  out.activity = [...acts.values()].sort((a, b) => a.at.localeCompare(b.at))
  return out
}

async function resolveConflict(text: string): Promise<void> {
  try {
    const fresh = await backend.getDb()
    if (fresh === 'none' || !isStore(fresh.db)) throw new Error('records file missing')
    const local = JSON.parse(text) as Store
    const base = synced ?? emptyStore()
    const mine = changedRecords(base, local)
    const theirs = changedRecords(base, fresh.db)
    const overlap = [...mine].some((k) => theirs.has(k))
    if (overlap) {
      set({ conflict: true })
      return
    }
    const merged = applyChanges(fresh.db, local, mine)
    synced = fresh.db as Store
    etag = fresh.etag
    loadInto(merged)
    onRecordsReplaced()
    latest = JSON.stringify(db)
  } catch {
    set({ conflict: true })
  }
}

// ------------------------------------------------------------------ start-up

function readLegacy(): Partial<Store> | null {
  try {
    const raw = readStoredText(LEGACY_KEY)
    if (!raw) return null
    const v: unknown = JSON.parse(raw)
    return isStore(v) ? v : null
  } catch {
    return null
  }
}

function recordCount(s: Partial<Store>): number {
  return COLLECTIONS.reduce((n, k) => n + ((s[k] as unknown[] | undefined)?.length ?? 0), 0)
}

function readCache(): Partial<Store> | null {
  try {
    const v: unknown = JSON.parse(readStoredText(CACHE_KEY) || 'null')
    return isStore(v) ? v : null
  } catch {
    return null
  }
}

function becomeWritable(): void {
  set({ mode: 'disk' })
  // The library is optional; a failure here (offline, read-only meanwhile) must not block the portal.
  applyBundledWorkbook().catch(() => undefined)
}

/** The agent on this PC, for tools. Cloud mode looks for it only once this browser has connected to one. */
async function detectAgent(): Promise<{ agent: AgentState; pc: WhoAmI | null }> {
  if (CLOUD && !getToken()) return { agent: { kind: 'unchecked' }, pc: null }
  await refreshLnaPermission()
  const agent = await agentClient.health()
  const pc = agent.kind === 'connected' ? await agentClient.whoami().catch(() => null) : null
  return { agent, pc }
}

/** Load the records. Safe to call again (Retry, after pairing or choosing the data folder). */
export async function initStore(): Promise<void> {
  configureSaving(block, onBatch)
  clearTimeout(timer)
  latest = null
  set({ mode: 'loading', saveError: null, conflict: false, migration: null, backups: [] })

  if (CLOUD) {
    const [{ agent, pc }, me] = await Promise.all([detectAgent(), cloudClient.me().catch((err: unknown) => err as Error)])
    const who: WhoAmI | null = me instanceof Error ? null : { windowsUser: me.user, displayName: me.displayName, role: me.role }
    setCurrentUser(who?.windowsUser ?? null)
    set({ agent, who, pc })
    if (me instanceof Error) {
      loadInto(readCache() ?? readLegacy() ?? {})
      const fix = me instanceof AgentError && me.fix ? ` ${me.fix}` : ''
      set({ mode: 'readonly', reason: `${me.message}${fix}` })
      onRecordsReplaced()
      return
    }
    await loadRecords()
    return
  }

  const { agent, pc } = await detectAgent()
  setCurrentUser(pc?.windowsUser ?? null)
  set({ agent, who: pc, pc })
  if (agent.kind === 'connected' && agent.dataRootSet && agent.dataRootOk) {
    await loadRecords()
    return
  }
  loadInto(readCache() ?? readLegacy() ?? {})
  set({ mode: 'readonly', reason: agentStateMessage(agent) })
  onRecordsReplaced()
}

/** Reads the records from the backend into the store (or explains why it can't). */
async function loadRecords(): Promise<void> {
  try {
    const found = await backend.getDb()
    const legacy = readLegacy()
    if (found === 'none') {
      etag = null
      synced = emptyStore()
      if (legacy && recordCount(legacy) > 0) {
        loadInto(legacy)
        set({ mode: 'choose', migration: { kind: 'copy', count: recordCount(legacy) } })
      } else {
        loadInto({})
        becomeWritable()
      }
    } else {
      const data = isStore(found.db) ? found.db : {}
      etag = found.etag
      synced = { ...emptyStore(), ...structuredClone(data) } as Store
      const changed = loadInto(data)
      writeStored(CACHE_KEY, JSON.stringify(db))
      becomeWritable()
      if (legacy && recordCount(legacy) > 0) set({ migration: { kind: 'merge', count: recordCount(legacy) } })
      if (changed) persist() // built-in tools added or corrected
    }
    onRecordsReplaced()
    return
  } catch (err) {
    if (err instanceof AgentError && err.code === 'db_corrupt') {
      loadInto(readCache() ?? {})
      const backups = Array.isArray(err.body.backups) ? (err.body.backups as string[]) : []
      set({ mode: 'corrupt', reason: err.message, backups })
      onRecordsReplaced()
      return
    }
    loadInto(readCache() ?? readLegacy() ?? {})
    const fix = err instanceof AgentError && err.fix ? ` ${err.fix}` : ''
    set({ mode: 'readonly', reason: err instanceof Error ? `${err.message}${fix}` : String(err) })
    onRecordsReplaced()
  }
}

const today = () => new Date().toISOString().slice(0, 10)

function retireLegacy(suffix: 'migrated' | 'skipped'): void {
  const raw = readStoredText(LEGACY_KEY)
  if (!raw) return
  writeStored(`${LEGACY_KEY}.${suffix}-${today()}`, raw)
  try {
    localStorage.removeItem(LEGACY_KEY)
  } catch {
    /* blocked storage: the key stays, and the question comes back next time */
  }
}

/** "Copy": the records this browser kept become this PC's records. */
export async function migrateCopy(): Promise<void> {
  const legacy = readLegacy() ?? {}
  loadInto(legacy)
  becomeWritable()
  set({ migration: null })
  latest = JSON.stringify(db)
  await flush()
  if (!state.saveError) retireLegacy('migrated')
  onRecordsReplaced()
}

/** "Skip": start from the seed; the browser's old records are kept aside, not deleted. */
export function migrateSkip(): void {
  retireLegacy('skipped')
  loadInto({})
  becomeWritable()
  set({ migration: null })
  onRecordsReplaced()
}

/** Union of the disk records and this browser's old records by id; on a clash the newer updatedAt wins. */
export function mergeStores(disk: Partial<Store>, local: Partial<Store>): { merged: Store; imported: { key: keyof Store; id: string }[] } {
  const merged = { ...emptyStore(), ...structuredClone(disk) } as Store
  const imported: { key: keyof Store; id: string }[] = []
  for (const k of COLLECTIONS) {
    const list = merged[k] as (Rec & { updatedAt?: string })[]
    for (const r of (local[k] ?? []) as (Rec & { updatedAt?: string })[]) {
      const i = list.findIndex((x) => x.id === r.id)
      if (i < 0) {
        list.push(structuredClone(r))
        imported.push({ key: k, id: r.id })
      } else if ((r.updatedAt ?? '') > (list[i].updatedAt ?? '')) {
        list[i] = structuredClone(r)
        imported.push({ key: k, id: r.id })
      }
    }
  }
  const acts = new Map<string, ActivityEvent>()
  for (const e of [...merged.activity, ...(local.activity ?? [])]) acts.set(e.id, e)
  merged.activity = [...acts.values()].sort((a, b) => a.at.localeCompare(b.at))
  return { merged, imported }
}

const ENTITY_OF: Partial<Record<keyof Store, ActivityEvent['entity']['type']>> = {
  tasks: 'task', issues: 'issue', testPlans: 'test_plan', testSuites: 'test_suite', testCases: 'test_case', testExecutions: 'test_execution',
  fieldCases: 'field_case', productionCases: 'production_case', knowledge: 'knowledge', tools: 'tool', automationScripts: 'automation_script',
}

/** "Merge": this browser's old records join the PC's records; each one is logged as imported. */
export async function migrateMerge(): Promise<number> {
  const legacy = readLegacy() ?? {}
  const { merged, imported } = mergeStores(db, legacy)
  loadInto(merged)
  const at = nowIso()
  for (const { key, id } of imported) {
    const type = ENTITY_OF[key]
    if (type) db.activity.push({ id: nextId('act'), at, actor: CURRENT_USER, entity: { type, id }, action: 'imported', summary: 'Merged in from this browser’s records' })
  }
  set({ migration: null })
  latest = JSON.stringify(db)
  await flush()
  if (!state.saveError) retireLegacy('migrated')
  onRecordsReplaced()
  return imported.length
}

/**
 * Cloud mode: "Copy records from this PC". The records this PC kept in its data folder (before the
 * shared records, or from the local portal) join the shared records, merged like an import: matched
 * by id, the newer one kept, nothing deleted. Returns how many were added or updated.
 */
export async function copyFromPc(): Promise<number> {
  if (!CLOUD) throw new Error('Records are already kept on this PC.')
  const b = block()
  if (b) throw new Error(`${b.message} ${b.fix}`)
  const found = await agentClient.getDb()
  if (found === 'none' || !isStore(found.db)) return 0
  const { merged, imported } = mergeStores(db, found.db)
  if (!imported.length) return 0
  loadInto(merged)
  const at = nowIso()
  for (const { key, id } of imported) {
    const type = ENTITY_OF[key]
    if (type) db.activity.push({ id: nextId('act'), at, actor: CURRENT_USER, entity: { type, id }, action: 'imported', summary: `Copied from the records on PC ${state.agent.kind === 'connected' ? state.agent.host : ''}`.trim() })
  }
  latest = JSON.stringify(db)
  await flush()
  onRecordsReplaced()
  if (state.saveError) throw new Error(`NOT SAVED: ${state.saveError.message}`)
  return imported.length
}

/** "Keep separate": don't merge; the browser's old records are kept aside. */
export function migrateDismiss(): void {
  retireLegacy('skipped')
  set({ migration: null })
}

/**
 * When the tab comes back into view: if another tab or the other portal saved meanwhile and this
 * tab has nothing unsaved, load the newer records.
 */
export async function refreshIfChanged(): Promise<boolean> {
  if (state.mode !== 'disk' || latest !== null || inFlight || state.saveError || state.conflict) return false
  try {
    const fresh = await backend.getDb()
    if (fresh === 'none' || fresh.etag === etag || !isStore(fresh.db) || latest !== null || inFlight) return false
    etag = fresh.etag
    synced = { ...emptyStore(), ...structuredClone(fresh.db) } as Store
    loadInto(fresh.db)
    writeStored(CACHE_KEY, JSON.stringify(db))
    onRecordsReplaced()
    return true
  } catch {
    return false // the next save reports a real problem
  }
}

/** Admin: restore the records file from a backup, then load it. */
export async function restoreFromBackup(from: string): Promise<void> {
  await backend.restoreDb(from)
  await initStore()
}

/** For tests: forget every module-level state. */
export function resetSyncForTests(): void {
  etag = null
  synced = null
  latest = null
  inFlight = null
  clearTimeout(timer)
  state = { mode: 'loading', agent: { kind: 'not_running' }, reason: '', who: null, pc: null, saving: false, saveError: null, conflict: false, migration: null, backups: [] }
}
