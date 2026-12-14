/**
 * The shipped AC charger test library is fetched from public/data only when it is added, once,
 * and is not part of the JavaScript bundle (B10-003).
 */
import JSON_FILE from '../../public/data/ac-charger-workbook.json?raw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Db = typeof import('./db')
type Excel = typeof import('./validationExcelService')
let store: Db
let excel: Excel

function memoryLocalStorage(): Storage {
  const m = new Map<string, string>()
  return {
    get length() {
      return m.size
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, String(v)),
  }
}

let fetches: string[]

beforeEach(async () => {
  ;(globalThis as { localStorage?: Storage }).localStorage = memoryLocalStorage()
  vi.resetModules() // a fresh in-memory cache of the library for each test
  store = await import('./db')
  excel = await import('./validationExcelService')
  store.loadInto({})
  fetches = []
  vi.stubGlobal('fetch', async (url: string) => {
    fetches.push(url)
    return new Response(JSON_FILE, { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('bundled test library (B10-003)', () => {
  it('is fetched from /data/ac-charger-workbook.json and added once', async () => {
    expect(store.bundledWorkbookPending()).toBe(true)
    await excel.applyBundledWorkbook()
    expect(fetches).toEqual(['/data/ac-charger-workbook.json'])
    expect(store.db.testPlans).toHaveLength(1)
    expect(store.db.testCases.length).toBeGreaterThan(300)
    expect(store.db.activity.some((a) => a.summary.startsWith(`Imported ${store.BUNDLED_WORKBOOK_FILE}`))).toBe(true)

    await excel.applyBundledWorkbook()
    expect(store.db.testPlans).toHaveLength(1)
    expect(store.bundledWorkbookPending()).toBe(false)
  })

  it('is not fetched when it was added before (the activity entry is on disk)', async () => {
    store.loadInto({ activity: [{ id: 'act-1', at: '2026-01-01T00:00:00.000Z', actor: 'x', entity: { type: 'test_plan', id: 'tp-1' }, action: 'created', summary: `Imported ${store.BUNDLED_WORKBOOK_FILE}: 1 plan` }] })
    await excel.applyBundledWorkbook()
    expect(fetches).toEqual([])
    expect(store.db.testPlans).toHaveLength(0)
  })

  it('a failed fetch adds nothing and is tried again next time', async () => {
    vi.stubGlobal('fetch', async () => new Response('', { status: 404 }))
    await expect(excel.applyBundledWorkbook()).rejects.toThrow(/HTTP 404/)
    expect(store.bundledWorkbookPending()).toBe(true)
    expect(store.db.testPlans).toHaveLength(0)
  })
})
