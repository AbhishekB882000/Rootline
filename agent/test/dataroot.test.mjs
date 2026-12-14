// Data root (A4-001) and sessions (A5-002): the same checks as rootline_common, the folder
// dialog, recheck, and the newest sessions from sessions_index.json.
import assert from 'node:assert/strict'
import { mkdir, readFile, rm, stat, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { checkDataRoot } from '../lib/dataRoot.mjs'
import { startAgent } from './helpers.mjs'

const exists = (p) => stat(p).then(() => true, () => false)

test('GET /v1/data-root: set and ok; not set', async () => {
  const a = await startAgent()
  const b = await startAgent({ dataRoot: false })
  try {
    const r = await a.req('GET', '/v1/data-root', { token: await a.pair() })
    assert.deepEqual(r.json, { path: a.dataRoot, set: true, ok: true, reason: null })
    const n = await b.req('GET', '/v1/data-root', { token: await b.pair() })
    assert.equal(n.json.set, false)
    assert.equal(n.json.ok, false)
  } finally {
    await a.done()
    await b.done()
  }
})

test('pick: the chosen folder is checked, saved atomically with a .bak, and audited', async () => {
  let chosen
  const a = await startAgent({ picker: async () => chosen })
  try {
    const token = await a.pair() // first pairing: admin
    chosen = path.join(a.tmp, 'New Data & é', 'sub')
    const r = await a.req('POST', '/v1/data-root/pick', { token })
    assert.equal(r.status, 200)
    assert.equal(r.json.path, chosen)
    assert.ok(await exists(chosen))
    const cfg = JSON.parse(await readFile(path.join(a.configDir, 'config.json'), 'utf8'))
    assert.equal(cfg.dataRoot, chosen)
    assert.deepEqual(cfg.ports, { dlb: 5011 }) // the rest of config.json is kept
    const bak = JSON.parse(await readFile(path.join(a.configDir, 'config.json.bak'), 'utf8'))
    assert.equal(bak.dataRoot, a.dataRoot)
    // Audited in the new data folder (the audit log follows the data root).
    const lines = (await readFile(path.join(chosen, 'audit.log'), 'utf8')).trim().split('\n').map((l) => JSON.parse(l))
    const line = lines.find((l) => l.action === 'data_root_set')
    assert.deepEqual(line.detail, { old: a.dataRoot, new: chosen })
  } finally {
    await a.done()
  }
})

test('pick: cancel is 204 and changes nothing; a folder inside the program folder is refused', async () => {
  let chosen = null
  const a = await startAgent({ picker: async () => chosen })
  try {
    const token = await a.pair()
    const before = await readFile(path.join(a.configDir, 'config.json'), 'utf8')
    const c = await a.req('POST', '/v1/data-root/pick', { token })
    assert.equal(c.status, 204)
    assert.equal(c.text, '')
    chosen = path.join(a.install, 'data')
    const r = await a.req('POST', '/v1/data-root/pick', { token })
    assert.equal(r.status, 400)
    assert.equal(r.json.error, 'data_root_unusable')
    assert.match(r.json.reason, /program folder/)
    assert.equal(await readFile(path.join(a.configDir, 'config.json'), 'utf8'), before)
  } finally {
    await a.done()
  }
})

test('recheck recreates a deleted data root and audits it; GET reports it missing first', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    await rm(a.dataRoot, { recursive: true, force: true })
    const g = await a.req('GET', '/v1/data-root', { token })
    assert.equal(g.json.ok, false)
    assert.match(g.json.reason, /does not exist/)
    const r = await a.req('POST', '/v1/data-root/recheck', { token })
    assert.equal(r.status, 200)
    assert.equal(r.json.ok, true)
    assert.ok(await exists(a.dataRoot))
    assert.ok((await a.auditLines()).some((l) => l.action === 'data_root_recreated'))
  } finally {
    await a.done()
  }
})

test('checkDataRoot: relative path, a file in the way, not enough space, missing drive', async () => {
  const a = await startAgent()
  try {
    const opts = { installDir: a.install, minFreeMB: 0 }
    await assert.rejects(checkDataRoot('relative\\data', opts), /not a full path/)
    const file = path.join(a.tmp, 'afile')
    await writeFile(file, 'x')
    await assert.rejects(checkDataRoot(file, opts), /file with that name/)
    await assert.rejects(checkDataRoot(a.dataRoot, { ...opts, minFreeMB: 1e12 }), /MB free/)
    if (process.platform === 'win32') {
      // A drive letter that does not exist: refused, and nothing is created anywhere else.
      const letters = 'QRSTUVWXYZ'.split('')
      for (const l of letters) {
        if (!(await exists(`${l}:\\`))) {
          await assert.rejects(checkDataRoot(`${l}:\\RootlineData`, opts), /drive .* not available/)
          break
        }
      }
    }
  } finally {
    await a.done()
  }
})

test('sessions?limit=2 returns the 2 newest of 3, newest first; no data root is 412', async () => {
  const a = await startAgent()
  const b = await startAgent({ dataRoot: false })
  try {
    const sessions = [
      { id: 'a', tool: 'SERIAL', start: '2026-12-14T09:00:00.000+05:30' },
      { id: 'c', tool: 'EVAC', start: '2026-12-14T04:00:00.000+00:00' }, // 09:30 +05:30: newest
      { id: 'b', tool: 'DLB', start: '2026-12-13T23:00:00.000+05:30' },
    ]
    await writeFile(path.join(a.dataRoot, 'sessions_index.json'), JSON.stringify({ schema: 1, sessions }))
    const r = await a.req('GET', '/v1/sessions?limit=2', { token: await a.pair() })
    assert.equal(r.status, 200)
    assert.deepEqual(r.json.sessions.map((s) => s.id), ['c', 'a'])
    const n = await b.req('GET', '/v1/sessions?limit=2', { token: await b.pair() })
    assert.equal(n.status, 412)
    assert.equal(n.json.error, 'data_root_not_set')
  } finally {
    await a.done()
    await b.done()
  }
})

test('open a session folder: only folders inside the data root that are in the index', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const inside = path.join(a.dataRoot, 'SERIAL', '2026-12', 'SERIAL_COM3_x')
    await mkdir(inside, { recursive: true })
    const sessions = [
      { id: 'ok', tool: 'SERIAL', start: '2026-12-14T09:00:00.000+05:30', dir: inside },
      { id: 'evil', tool: 'X', start: '2026-12-14T09:00:00.000+05:30', dir: a.install },
      { id: 'gone', tool: 'X', start: '2026-12-14T09:00:00.000+05:30', dir: path.join(a.dataRoot, 'nope') },
    ]
    await writeFile(path.join(a.dataRoot, 'sessions_index.json'), JSON.stringify({ schema: 1, sessions }))
    assert.equal((await a.req('POST', '/v1/sessions/ok/open', { token })).status, 200)
    assert.deepEqual(a.opened, [inside])
    assert.equal((await a.req('POST', '/v1/sessions/evil/open', { token })).json.error, 'outside_data_root')
    assert.equal((await a.req('POST', '/v1/sessions/gone/open', { token })).json.error, 'session_folder_missing')
    assert.equal((await a.req('POST', '/v1/sessions/nobody/open', { token })).json.error, 'unknown_session')
    assert.equal(a.opened.length, 1)
  } finally {
    await a.done()
  }
})

test('sessions: no index yet is an empty list; a damaged index is reported and left alone', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    assert.deepEqual((await a.req('GET', '/v1/sessions', { token })).json.sessions, [])
    const idx = path.join(a.dataRoot, 'sessions_index.json')
    await writeFile(idx, '{broken')
    const r = await a.req('GET', '/v1/sessions', { token })
    assert.equal(r.status, 409)
    assert.equal(r.json.error, 'index_corrupt')
    assert.equal(await readFile(idx, 'utf8'), '{broken')
    await mkdir(path.join(a.dataRoot, 'x'), { recursive: true })
  } finally {
    await a.done()
  }
})
