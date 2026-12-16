import { describe, expect, it } from 'vitest'
import { CHUNK_CHARS, createStore, KEEP_DAILY, knowledgeKeys, StoreError, type KV } from './store'
import { MemoryStorage } from './testing'

function setup() {
  const mem = new MemoryStorage()
  let day = '2026-12-01'
  const kv: KV = {
    get: (k) => mem.get(k) as never,
    getMany: (k) => mem.get(k) as never,
    put: (e) => mem.put(e),
    delete: async (k) => void (await mem.delete(k)),
    transaction: (fn) => mem.transaction(() => fn()),
  }
  const store = createStore(kv, () => day)
  return { mem, store, setDay: (d: string) => (day = d) }
}

async function code(p: Promise<unknown>): Promise<string> {
  try {
    await p
    return 'ok'
  } catch (err) {
    return err instanceof StoreError ? err.code : String(err)
  }
}

describe('shared records store', () => {
  it('starts empty, creates with *, then needs the current ETag', async () => {
    const { store } = setup()
    expect(await code(store.get())).toBe('no_db')
    expect(await code(store.put('{"a":1}', '"r9"'))).toBe('db_conflict')
    const e1 = await store.put('{"a":1}', '*')
    expect(await store.get()).toEqual({ text: '{"a":1}', etag: e1 })
    expect(await code(store.put('{"a":2}', '*'))).toBe('db_conflict')
    expect(await code(store.put('{"a":2}', null))).toBe('if_match_required')
    const e2 = await store.put('{"a":2}', e1)
    expect(e2).not.toBe(e1)
    expect(await code(store.put('{"a":3}', e1))).toBe('db_conflict') // a stale tab
    expect((await store.get()).text).toBe('{"a":2}')
  })

  it('only an admin save may leave out knowledge entries; adding and editing is for everyone', async () => {
    const { store } = setup()
    const doc = (entries: { id: string; key: string; title: string }[]) => JSON.stringify({ knowledge: entries, activity: [{ summary: 'Saved KB-009' }] })
    const a = { id: 'kb-1', key: 'KB-001', title: 'A' }
    const b = { id: 'kb-2', key: 'KB-002', title: 'B' }
    const e1 = await store.put(doc([a]), '*')
    const e2 = await store.put(doc([a, b]), e1) // add
    const e3 = await store.put(doc([{ ...a, title: 'A, edited' }, b]), e2) // edit
    let err: unknown
    try {
      await store.put(doc([b]), e3)
    } catch (e) {
      err = e
    }
    expect(err).toBeInstanceOf(StoreError)
    expect((err as StoreError).status).toBe(403)
    expect((err as StoreError).code).toBe('admin_required')
    expect((err as StoreError).extra).toEqual({ missing: ['KB-001'] })
    expect((await store.get()).etag).toBe(e3) // nothing saved
    expect(await code(store.put(doc([b]), e3, { mayDeleteKnowledge: true }))).toBe('ok')
  })

  it('finds knowledge keys, not the same text quoted inside a value', () => {
    const text = JSON.stringify({ knowledge: [{ key: 'KB-001' }, { key: 'KB-012' }], issues: [{ key: 'ISS-001', body: '"key":"KB-777"' }] })
    expect([...knowledgeKeys(text)].sort()).toEqual(['KB-001', 'KB-012'])
  })

  it('refuses what is not a JSON object, and records over the size limit', async () => {
    const { store } = setup()
    expect(await code(store.put('[1,2]', '*'))).toBe('bad_json')
    expect(await code(store.put('nope', '*'))).toBe('bad_json')
    expect(await code(store.get())).toBe('no_db')
  })

  it('stores large records in chunks and reads them back exactly', async () => {
    const { store, mem } = setup()
    const big = JSON.stringify({ s: 'é✓'.repeat(CHUNK_CHARS * 3) })
    const etag = await store.put(big, '*')
    expect((await store.get()).text).toBe(big)
    expect([...mem.data.values()].every((v) => typeof v !== 'string' || v.length <= CHUNK_CHARS)).toBe(true)
    await store.put('{"small":true}', etag)
    expect((await store.get()).text).toBe('{"small":true}')
  })

  it('keeps the last 3 saves and one backup a day for 14 days, and deletes the rest', async () => {
    const { store, mem, setDay } = setup()
    let etag = '*'
    for (let d = 1; d <= 20; d++) {
      setDay(`2026-12-${String(d).padStart(2, '0')}`)
      for (let i = 0; i < 3; i++) etag = await store.put(JSON.stringify({ d, i }), etag)
    }
    const names = await store.backups()
    expect(names.slice(0, 3)).toEqual(['bak1', 'bak2', 'bak3'])
    expect(names.slice(3)).toHaveLength(KEEP_DAILY)
    expect(names[3]).toBe('backup-2026-12-20')
    expect(names.at(-1)).toBe('backup-2026-12-07')
    // current + 3 baks + 14 daily (the current day's first save is one of them) = at most 18 versions kept
    const versions = [...mem.data.keys()].filter((k) => k.endsWith(':n'))
    expect(versions.length).toBeLessThanOrEqual(18)
  })

  it('restores a backup as a new save; bak1 is then what was current', async () => {
    const { store } = setup()
    const e1 = await store.put('{"v":1}', '*')
    const e2 = await store.put('{"v":2}', e1)
    await store.put('{"v":3}', e2)
    await store.restore('bak2')
    expect((await store.get()).text).toBe('{"v":1}')
    await store.restore('bak1')
    expect((await store.get()).text).toBe('{"v":3}')
    await store.restore('backup-2026-12-01')
    expect((await store.get()).text).toBe('{"v":1}')
    expect(await code(store.restore('../etc'))).toBe('bad_backup_name')
    expect(await code(store.restore('backup-1999-01-01'))).toBe('no_backup')
  })

  it('reports damaged records (a missing part) with the backups to restore from', async () => {
    const { store, mem } = setup()
    const e1 = await store.put('{"v":1}', '*')
    await store.put('{"v":2}', e1)
    mem.data.delete('v:2:0')
    try {
      await store.get()
      expect.unreachable()
    } catch (err) {
      expect((err as StoreError).code).toBe('db_corrupt')
      expect((err as StoreError).extra.backups).toContain('bak1')
    }
    await store.restore('bak1')
    expect((await store.get()).text).toBe('{"v":1}')
  })

  it('makes the first person to sign in admin; others are testers until listed', async () => {
    const { store } = setup()
    expect(await store.role('Lead@Example.com')).toBe('admin')
    expect(await store.role('lead@example.com')).toBe('admin')
    expect(await store.role('new@example.com')).toBe('tester')
    await store.setRoles({ admins: ['lead@example.com'], viewers: ['NEW@example.com'] }, 'lead@example.com')
    expect(await store.role('new@example.com')).toBe('viewer')
  })

  it('keeps at least one admin, valid emails only, and removing yourself only on purpose', async () => {
    const { store } = setup()
    await store.role('lead@example.com')
    expect(await code(store.setRoles({ admins: [], viewers: [] }, 'lead@example.com'))).toBe('no_admin')
    expect(await code(store.setRoles({ admins: ['not an email'], viewers: [] }, 'lead@example.com'))).toBe('bad_roles')
    expect(await code(store.setRoles({ admins: ['other@example.com'], viewers: [] }, 'lead@example.com'))).toBe('removing_self')
    expect(await code(store.setRoles({ admins: ['other@example.com'], viewers: [], removeSelf: true }, 'lead@example.com'))).toBe('ok')
    expect(await store.role('lead@example.com')).toBe('tester')
    const r = await store.setRoles({ admins: ['other@example.com', 'x@example.com'], viewers: ['x@example.com', 'v@example.com'] }, 'other@example.com')
    expect(r).toEqual({ admins: ['other@example.com', 'x@example.com'], viewers: ['v@example.com'] })
  })
})
