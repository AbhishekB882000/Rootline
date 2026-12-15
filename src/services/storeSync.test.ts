/**
 * Records on disk through the agent (D3, A5-001): actor, read-only mode, NOT SAVED, conflicts,
 * a damaged file, and the one-time copy from browser storage. The agent is faked in memory.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { setTransport } from './agentClient'
import { CURRENT_USER, db, WriteBlockedError } from './db'
import { tasksService } from './tasksService'
import { applyChanges, changedRecords, flush, getSyncState, initStore, migrateCopy, resetSyncForTests } from './storeSync'

const WIN_USER = 'LAB\\engineer7'

interface FakeAgent {
  running: boolean
  paired: boolean
  dataRootSet: boolean
  role: 'viewer' | 'tester' | 'admin'
  file: string | null
  version: number
  failPut: boolean
  puts: string[]
}

let agent: FakeAgent
const etag = () => `"v${agent.version}"`

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

function install(): void {
  setTransport({
    fetch: async (url, init) => {
      if (!agent.running) throw new TypeError('fetch failed')
      const path = new URL(url).pathname
      const method = init.method ?? 'GET'
      if (path === '/v1/health') return json(200, { agent: 'rootline', version: '1.0.0', apiVersion: 1, paired: agent.paired, user: WIN_USER, host: 'BENCH-1', dataRootSet: agent.dataRootSet, dataRootOk: true })
      if (path === '/v1/whoami') return json(200, { windowsUser: WIN_USER, displayName: 'engineer7', role: agent.role })
      if (path === '/v1/db' && method === 'GET') {
        if (agent.file === null) return json(404, { error: 'no_db' })
        try {
          JSON.parse(agent.file)
        } catch {
          return json(409, { error: 'db_corrupt', message: 'The portal records file (portal\\db.json) is damaged.', backups: ['bak1', 'backup-2026-12-13'] })
        }
        return new Response(agent.file, { status: 200, headers: { ETag: etag() } })
      }
      if (path === '/v1/db' && method === 'PUT') {
        if (agent.failPut) return json(409, { error: 'data_root_unavailable', message: 'The data folder E:\\Data can’t be used: drive E: not available.', fix: 'Plug in the drive.' })
        const ifMatch = new Headers(init.headers).get('If-Match')
        const ok = agent.file === null ? ifMatch === '*' : ifMatch === etag()
        if (!ok) return json(412, { error: 'db_conflict', etag: agent.file === null ? null : etag() })
        agent.file = String(init.body)
        agent.version += 1
        agent.puts.push(agent.file)
        return json(200, { saved: true, etag: etag() }, { ETag: etag() })
      }
      return json(404, { error: 'not_found' })
    },
  })
}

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

const settle = async () => {
  await new Promise((r) => setTimeout(r, 0)) // persist() batches at the end of the tick
  await flush()
}

const newTask = async (title: string) => tasksService.create({ title, description: '', category: 'validation', priority: 'medium', planned: true, links: [] } as never)

beforeEach(async () => {
  agent = { running: true, paired: true, dataRootSet: true, role: 'tester', file: null, version: 1, failPut: false, puts: [] }
  ;(globalThis as { localStorage?: Storage }).localStorage = memoryLocalStorage()
  resetSyncForTests()
  install()
})

describe('identity (A2-002)', () => {
  it("a new record's actor is the whoami Windows user, even when the previous record has another actor", async () => {
    agent.file = JSON.stringify({ activity: [{ id: 'act-1', at: '2026-01-01T00:00:00.000Z', actor: 'someone else', entity: { type: 'task', id: 't-1' }, action: 'created', summary: 'x' }], tasks: [] })
    await initStore()
    expect(getSyncState().mode).toBe('disk')
    expect(CURRENT_USER).toBe(WIN_USER)
    await newTask('Check CP state B')
    expect(db.activity.at(-1)?.actor).toBe(WIN_USER)
  })

  it('not connected: the actor is "unknown (read-only)"', async () => {
    agent.running = false
    await initStore()
    expect(CURRENT_USER).toBe('unknown (read-only)')
  })
})

describe('read-only mode', () => {
  it('no agent: changes are refused with the reason, and nothing changes in memory', async () => {
    agent.running = false
    await initStore()
    expect(getSyncState().mode).toBe('readonly')
    expect(getSyncState().reason).toContain('The Rootline Agent is not running on this PC')
    const before = db.tasks.length
    await expect(newTask('x')).rejects.toBeInstanceOf(WriteBlockedError)
    expect(db.tasks.length).toBe(before)
  })

  it('no data folder: read-only; a viewer can read but not change', async () => {
    agent.dataRootSet = false
    await initStore()
    expect(getSyncState().mode).toBe('readonly')
    agent.dataRootSet = true
    agent.role = 'viewer'
    await initStore()
    expect(getSyncState().mode).toBe('disk')
    await expect(newTask('x')).rejects.toThrow(/viewer role/)
  })
})

describe('saving', () => {
  it('creates db.json with If-Match * and saves later changes with the ETag', async () => {
    await initStore()
    await newTask('first')
    await settle()
    expect(agent.puts.length).toBe(1)
    await newTask('second')
    await settle()
    expect(agent.puts.length).toBe(2)
    expect(JSON.parse(agent.file!).tasks.map((t: { title: string }) => t.title)).toEqual(['first', 'second'])
  })

  it('a failed save shows NOT SAVED and blocks further edits until Retry works', async () => {
    await initStore()
    agent.failPut = true
    await newTask('lost?')
    await settle()
    expect(getSyncState().saveError?.message).toContain('drive E: not available')
    await expect(newTask('blocked')).rejects.toThrow(/NOT SAVED/)
    agent.failPut = false
    await flush()
    expect(getSyncState().saveError).toBeNull()
    expect(JSON.parse(agent.file!).tasks.map((t: { title: string }) => t.title)).toEqual(['lost?'])
  })
})

describe('conflicts between tabs / the hosted and local portal', () => {
  it('different records: merged and saved; the same record: conflict banner', async () => {
    await initStore()
    await newTask('mine')
    await settle()
    // Another window saves a different new task meanwhile.
    const other = JSON.parse(agent.file!)
    other.tasks.push({ ...other.tasks[0], id: 'task-9999', title: 'theirs' })
    agent.file = JSON.stringify(other)
    agent.version += 1
    await newTask('mine 2')
    await settle()
    expect(getSyncState().conflict).toBe(false)
    expect(JSON.parse(agent.file!).tasks.map((t: { title: string }) => t.title).sort()).toEqual(['mine', 'mine 2', 'theirs'])

    // Now both change the same task.
    const id = db.tasks[0].id
    const again = JSON.parse(agent.file!)
    again.tasks.find((t: { id: string }) => t.id === id).title = 'changed elsewhere'
    agent.file = JSON.stringify(again)
    agent.version += 1
    await tasksService.update(id, { title: 'changed here' } as never)
    await settle()
    expect(getSyncState().conflict).toBe(true)
    expect(JSON.parse(agent.file!).tasks.find((t: { id: string }) => t.id === id).title).toBe('changed elsewhere')
    await expect(newTask('after')).rejects.toThrow(/changed in another tab/)
  })

  it('changedRecords / applyChanges', () => {
    const base = { tasks: [{ id: 'a', v: 1 }, { id: 'b', v: 1 }] } as never
    const mine = { tasks: [{ id: 'a', v: 2 }, { id: 'b', v: 1 }, { id: 'c', v: 1 }] } as never
    expect([...changedRecords(base, mine)].sort()).toEqual(['tasks:a', 'tasks:c'])
    const disk = { tasks: [{ id: 'a', v: 1 }] } as never
    const out = applyChanges(disk, mine, changedRecords(base, mine))
    expect(out.tasks).toEqual([{ id: 'a', v: 2 }, { id: 'c', v: 1 }])
  })
})

describe('damaged records file', () => {
  it('db_corrupt: corrupt mode with the backups; nothing is written', async () => {
    agent.file = '{"tasks": [trunc'
    await initStore()
    expect(getSyncState().mode).toBe('corrupt')
    expect(getSyncState().backups).toEqual(['bak1', 'backup-2026-12-13'])
    await expect(newTask('x')).rejects.toBeInstanceOf(WriteBlockedError)
    await settle()
    expect(agent.puts.length).toBe(0)
    expect(agent.file).toBe('{"tasks": [trunc')
  })
})

describe('migration from browser storage', () => {
  it('disk empty + records in this browser: asks; Copy creates db.json and keeps the old key aside', async () => {
    const legacy = { tasks: [{ id: 'task-1', key: 'TSK-1', title: 'old one', description: '', category: 'validation', priority: 'medium', status: 'todo', planned: true, links: [], createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z' }] }
    localStorage.setItem('rootline.db.v1', JSON.stringify(legacy))
    await initStore()
    expect(getSyncState().mode).toBe('choose')
    expect(getSyncState().migration).toEqual({ kind: 'copy', count: 1 })
    await expect(newTask('x')).rejects.toThrow(/Decide first/)
    await migrateCopy()
    expect(getSyncState().mode).toBe('disk')
    expect(JSON.parse(agent.file!).tasks[0].title).toBe('old one')
    expect(localStorage.getItem('rootline.db.v1')).toBeNull()
    const kept = Object.keys(Object.fromEntries([...Array(localStorage.length).keys()].map((i) => [localStorage.key(i), 1]))).find((k) => k?.startsWith('rootline.db.v1.migrated-'))
    expect(kept).toBeTruthy()
  })
})
