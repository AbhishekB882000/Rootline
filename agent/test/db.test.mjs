// /v1/db (D3, A5-001, A5-003): ETag flow, corruption, rolling and daily backups, restore.
import assert from 'node:assert/strict'
import { mkdtemp, readdir, readFile, rm, writeFile, mkdir } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { createDb, etagOf, KEEP_DAILY } from '../lib/db.mjs'
import { startAgent } from './helpers.mjs'

const put = (a, token, body, ifMatch) => a.req('PUT', '/v1/db', { token, raw: JSON.stringify(body), headers: ifMatch === undefined ? {} : { 'If-Match': ifMatch } })

test('ETag flow: first save with *, GET -> PUT with If-Match 200, old ETag 412, no If-Match 428', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const none = await a.req('GET', '/v1/db', { token })
    assert.equal(none.status, 404)
    assert.equal(none.json.error, 'no_db')

    const first = await put(a, token, { v: 1 }, '*')
    assert.equal(first.status, 200)
    const g = await a.req('GET', '/v1/db', { token })
    assert.equal(g.status, 200)
    assert.deepEqual(g.json, { v: 1 })
    assert.equal(g.headers.etag, first.headers.etag)
    assert.equal(g.headers['access-control-expose-headers'], 'ETag')

    const second = await put(a, token, { v: 2 }, g.headers.etag)
    assert.equal(second.status, 200)
    const stale = await put(a, token, { v: 3 }, g.headers.etag)
    assert.equal(stale.status, 412)
    assert.equal(stale.json.error, 'db_conflict')
    assert.equal(stale.json.etag, second.headers.etag)
    assert.equal((await put(a, token, { v: 3 }, '*')).status, 412) // * only creates
    const missing = await put(a, token, { v: 3 })
    assert.equal(missing.status, 428)
    assert.deepEqual((await a.req('GET', '/v1/db', { token })).json, { v: 2 })
  } finally {
    await a.done()
  }
})

test('corrupt db.json: GET 409 with the backups, the file is not touched; restore keeps it aside', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair() // admin
    const tag = (await put(a, token, { v: 1 }, '*')).headers.etag
    await put(a, token, { v: 2 }, tag)
    const db = path.join(a.dataRoot, 'portal', 'db.json')
    await writeFile(db, '{"v": 2, trunc')
    const r = await a.req('GET', '/v1/db', { token })
    assert.equal(r.status, 409)
    assert.equal(r.json.error, 'db_corrupt')
    assert.ok(r.json.backups.includes('bak1'))
    assert.ok(r.json.backups.some((b) => b.startsWith('backup-')))
    assert.equal(await readFile(db, 'utf8'), '{"v": 2, trunc')

    const res = await a.req('POST', '/v1/db/restore', { token, body: { from: 'bak1' } })
    assert.equal(res.status, 200)
    assert.deepEqual((await a.req('GET', '/v1/db', { token })).json, { v: 1 })
    const names = await readdir(path.join(a.dataRoot, 'portal'))
    const kept = names.find((n) => n.startsWith('db.json.corrupt-'))
    assert.ok(kept)
    assert.equal(await readFile(path.join(a.dataRoot, 'portal', kept), 'utf8'), '{"v": 2, trunc')
    assert.ok((await a.auditLines()).some((l) => l.action === 'db_restore' && l.detail === 'bak1'))
    assert.equal((await a.req('POST', '/v1/db/restore', { token, body: { from: '../config' } })).status, 400)
  } finally {
    await a.done()
  }
})

test('3 rolling .bak files; one backup per day, 14 kept', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'rl-db-'))
  try {
    let day = new Date(2026, 0, 1, 12)
    const db = createDb({ root: async () => dir, now: () => day })
    await mkdir(path.join(dir, 'portal'))
    let tag = '*'
    for (let i = 1; i <= 20; i++) {
      const text = JSON.stringify({ v: i })
      tag = (await db.put(text, tag)).etag
      assert.equal(tag, etagOf(Buffer.from(text)))
      day = new Date(day.getTime() + 24 * 3600 * 1000)
    }
    const names = (await readdir(path.join(dir, 'portal'))).sort()
    assert.deepEqual(names.filter((n) => n.startsWith('db.json')), ['db.json', 'db.json.bak1', 'db.json.bak2', 'db.json.bak3'])
    const read = async (n) => JSON.parse(await readFile(path.join(dir, 'portal', n), 'utf8')).v
    assert.deepEqual([await read('db.json'), await read('db.json.bak1'), await read('db.json.bak2'), await read('db.json.bak3')], [20, 19, 18, 17])
    const daily = names.filter((n) => n.startsWith('backup-'))
    assert.equal(daily.length, KEEP_DAILY)
    assert.equal(daily.at(-1), 'backup-2026-01-20.json')
    assert.equal(daily[0], 'backup-2026-01-07.json')
    assert.ok(!names.some((n) => n.endsWith('.tmp')))
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
})

test('two saves at once: one wins, the other gets 412 (no lost update)', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const tag = (await put(a, token, { v: 0 }, '*')).headers.etag
    const results = await Promise.all([put(a, token, { v: 'A' }, tag), put(a, token, { v: 'B' }, tag)])
    assert.deepEqual(results.map((r) => r.status).sort(), [200, 412])
  } finally {
    await a.done()
  }
})

test('/v1/db without a data root: 412 data_root_not_set; body over 10 MB: 413', async () => {
  const a = await startAgent({ dataRoot: false })
  const b = await startAgent()
  try {
    const r = await a.req('GET', '/v1/db', { token: await a.pair() })
    assert.equal(r.status, 412)
    assert.equal(r.json.error, 'data_root_not_set')
    const big = await put(b, await b.pair(), { x: 'y'.repeat(10 * 1024 * 1024) }, '*')
    assert.equal(big.status, 413)
    const ok = await put(b, await b.pair(), { x: 'y'.repeat(2 * 1024 * 1024) }, '*')
    assert.equal(ok.status, 200) // larger than the 1 MB limit of other endpoints
  } finally {
    await a.done()
    await b.done()
  }
})

test('knowledge entries: a tester adds and edits them; only an admin save may leave one out (403)', async () => {
  const a = await startAgent({ roles: { admins: ['OTHER\\boss'], viewers: [] } })
  try {
    const token = await a.pair()
    const k1 = { id: 'kb-1', key: 'KB-001', title: 'A' }
    const k2 = { id: 'kb-2', key: 'KB-002', title: 'B' }
    const r1 = await put(a, token, { knowledge: [k1] }, '*')
    const r2 = await put(a, token, { knowledge: [k1, k2] }, r1.headers.etag)
    const r3 = await put(a, token, { knowledge: [{ ...k1, title: 'A, edited' }, k2] }, r2.headers.etag)
    assert.equal(r3.status, 200)
    const del = await put(a, token, { knowledge: [k2] }, r3.headers.etag)
    assert.equal(del.status, 403)
    assert.equal(del.json.error, 'admin_required')
    assert.deepEqual(del.json.missing, ['KB-001'])
    assert.equal((await a.req('GET', '/v1/db', { token })).headers.etag, r3.headers.etag)
  } finally {
    await a.done()
  }
})

test('knowledge entries: an admin may delete one', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair() // the first pairing makes this user admin
    const r1 = await put(a, token, { knowledge: [{ id: 'kb-1', key: 'KB-001' }] }, '*')
    const r2 = await put(a, token, { knowledge: [] }, r1.headers.etag)
    assert.equal(r2.status, 200)
  } finally {
    await a.done()
  }
})
