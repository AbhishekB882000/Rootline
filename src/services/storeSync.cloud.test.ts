/**
 * Shared records (hosted portal, RECORDS_MODE cloud): the signed-in email is the actor, the agent
 * is not looked for until this browser has connected to one, saving uses the cloud ETag, and
 * "Copy records from this PC" merges the PC's records in. The cloud and the agent are faked.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const EMAIL = 'eng@example.com'

interface FakeCloud {
  me: { status: number; body: unknown }
  role: 'viewer' | 'tester' | 'admin'
  file: string | null
  version: number
  puts: string[]
}
let cloud: FakeCloud
let agentCalls: string[]
let pcFile: string | null

/** A stored task with every field the store expects. */
const task = (id: string, title: string, updatedAt: string) => ({
  id, title, description: '', category: 'validation', priority: 'medium', status: 'todo', planned: true, links: [], createdAt: updatedAt, updatedAt,
})

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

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

async function load() {
  vi.resetModules()
  vi.stubEnv('VITE_RECORDS', 'cloud')
  const config = await import('@/config')
  const agentClient = await import('./agentClient')
  const cloudClient = await import('./cloudClient')
  const dbm = await import('./db')
  const sync = await import('./storeSync')
  const { tasksService } = await import('./tasksService')
  expect(config.RECORDS_MODE).toBe('cloud')

  cloudClient.setCloudFetch(async (url, init) => {
    const path = url.replace('/api/v1', '')
    const method = init.method ?? 'GET'
    if (path === '/me') return cloud.me.status === 200 ? json(200, { user: EMAIL, displayName: 'eng', role: cloud.role }) : json(cloud.me.status, cloud.me.body)
    if (path === '/db' && method === 'GET') {
      if (cloud.file === null) return json(404, { error: 'no_db' })
      return new Response(cloud.file, { status: 200, headers: { ETag: `"r${cloud.version}"` } })
    }
    if (path === '/db' && method === 'PUT') {
      const ifMatch = new Headers(init.headers).get('If-Match')
      const ok = cloud.file === null ? ifMatch === '*' : ifMatch === `"r${cloud.version}"`
      if (!ok) return json(412, { error: 'db_conflict' })
      cloud.file = String(init.body)
      cloud.version += 1
      cloud.puts.push(cloud.file)
      return json(200, { etag: `"r${cloud.version}"` }, { ETag: `"r${cloud.version}"` })
    }
    return json(404, { error: 'not_found' })
  })
  agentClient.setTransport({
    fetch: async (url) => {
      const path = new URL(url).pathname
      agentCalls.push(path)
      if (path === '/v1/health') return json(200, { agent: 'rootline', version: '1.0.0', apiVersion: 1, paired: true, user: 'LAB\\eng', host: 'BENCH-1', dataRootSet: true, dataRootOk: true })
      if (path === '/v1/whoami') return json(200, { windowsUser: 'LAB\\eng', displayName: 'eng', role: 'admin' })
      if (path === '/v1/db') return pcFile === null ? json(404, { error: 'no_db' }) : new Response(pcFile, { status: 200, headers: { ETag: '"pc"' } })
      return json(404, { error: 'not_found' })
    },
  })
  const settle = async () => {
    await new Promise((r) => setTimeout(r, 0))
    await sync.flush()
  }
  const newTask = async (title: string) => tasksService.create({ title, description: '', category: 'validation', priority: 'medium', planned: true, links: [] } as never)
  const editTask = async (id: string, title: string) => tasksService.update(id, { title })
  return { ...sync, ...dbm, newTask, editTask, settle, current: () => dbm.CURRENT_USER }
}

beforeEach(() => {
  cloud = { me: { status: 200, body: {} }, role: 'tester', file: null, version: 1, puts: [] }
  agentCalls = []
  pcFile = null
  ;(globalThis as { localStorage?: Storage }).localStorage = memoryLocalStorage()
})

describe('shared records (cloud)', () => {
  it('loads without an agent and without looking for one; the signed-in email is the actor', async () => {
    cloud.file = JSON.stringify({ tasks: [] })
    const s = await load()
    await s.initStore()
    expect(s.getSyncState().mode).toBe('disk')
    expect(s.getSyncState().agent.kind).toBe('unchecked')
    expect(agentCalls).toEqual([]) // no local network access prompt for people without an agent
    expect(s.current()).toBe(EMAIL)
    await s.newTask('Check CP state B')
    await s.settle()
    expect(s.db.activity.at(-1)?.actor).toBe(EMAIL)
    expect(JSON.parse(cloud.file!).tasks[0].title).toBe('Check CP state B')
  })

  it('creates the shared records with If-Match * and saves with the ETag after that', async () => {
    const s = await load()
    await s.initStore()
    await s.newTask('first')
    await s.settle()
    await s.newTask('second')
    await s.settle()
    expect(cloud.puts).toHaveLength(2)
    expect(JSON.parse(cloud.file!).tasks.map((t: { title: string }) => t.title)).toEqual(['first', 'second'])
  })

  it('merges a save that clashes with someone else’s change to other records', async () => {
    cloud.file = JSON.stringify({ tasks: [] })
    const s = await load()
    await s.initStore()
    // someone else saves meanwhile
    cloud.file = JSON.stringify({ tasks: [task('task-other', 'theirs', '2026-12-15T00:00:00.000Z')] })
    cloud.version += 1
    await s.newTask('mine')
    await s.settle()
    await s.settle()
    expect(s.getSyncState().conflict).toBe(false)
    expect(JSON.parse(cloud.file!).tasks.map((t: { title: string }) => t.title).sort()).toEqual(['mine', 'theirs'])
  })

  it('an edit is still there after the page is reloaded', async () => {
    cloud.file = JSON.stringify({ tasks: [task('task-1', 'before', '2026-12-10T00:00:00.000Z')] })
    let s = await load()
    await s.initStore()
    await s.editTask('task-1', 'after')
    await s.settle()
    s = await load() // reload
    await s.initStore()
    expect(s.db.tasks[0].title).toBe('after')
  })

  it('leaving during the save delay: the save starts at once and the browser asks first', async () => {
    cloud.file = JSON.stringify({ tasks: [task('task-1', 'before', '2026-12-10T00:00:00.000Z')] })
    let s = await load()
    await s.initStore()
    const quiet = { preventDefault: vi.fn(), returnValue: 'x' }
    s.onBeforeUnload(quiet)
    expect(quiet.preventDefault).not.toHaveBeenCalled() // nothing pending: no prompt
    await s.editTask('task-1', 'quick edit')
    await new Promise((r) => setTimeout(r, 0)) // the store hands the change over at the end of the tick
    expect(s.hasUnsavedChanges()).toBe(true)
    const leaving = { preventDefault: vi.fn(), returnValue: 'x' }
    s.onBeforeUnload(leaving)
    expect(leaving.preventDefault).toHaveBeenCalled()
    expect(leaving.returnValue).toBe('')
    await new Promise((r) => setTimeout(r, 20)) // far less than the 500 ms save delay
    expect(s.hasUnsavedChanges()).toBe(false)
    expect(JSON.parse(cloud.file!).tasks[0].title).toBe('quick edit')
    s = await load() // reload
    await s.initStore()
    expect(s.db.tasks[0].title).toBe('quick edit')
  })

  it('not signed in, or the login not set up: read-only, with the reason and the fix', async () => {
    cloud.me = { status: 503, body: { error: 'login_not_set_up', message: 'Shared records are switched off until the Cloudflare Access login is set up for this site.', fix: 'An admin turns on Cloudflare Access.' } }
    let s = await load()
    await s.initStore()
    expect(s.getSyncState().mode).toBe('readonly')
    expect(s.getSyncState().reason).toContain('Cloudflare Access')
    await expect(s.newTask('x')).rejects.toBeInstanceOf(s.WriteBlockedError)
    cloud.me = { status: 401, body: { error: 'not_signed_in', message: 'You are not signed in to Rootline.', fix: 'Reload the page to sign in again.' } }
    s = await load()
    await s.initStore()
    expect(s.getSyncState().reason).toContain('Reload the page')
  })

  it('a viewer reads the shared records but can’t change them', async () => {
    cloud.file = JSON.stringify({ tasks: [] })
    cloud.role = 'viewer'
    const s = await load()
    await s.initStore()
    expect(s.getSyncState().mode).toBe('disk')
    await expect(s.newTask('x')).rejects.toThrow(/viewer role/)
  })

  it('a browser that connected to an agent sees it, and can copy that PC’s records in', async () => {
    localStorage.setItem('rootline.agent.v1', 'token-1')
    cloud.file = JSON.stringify({ tasks: [task('task-1', 'shared', '2026-12-10T00:00:00.000Z')] })
    pcFile = JSON.stringify({ tasks: [task('task-1', 'older on PC', '2026-12-01T00:00:00.000Z'), task('task-pc', 'only on PC', '2026-12-02T00:00:00.000Z')] })
    const s = await load()
    await s.initStore()
    expect(s.getSyncState().agent.kind).toBe('connected')
    expect(s.getSyncState().pc?.windowsUser).toBe('LAB\\eng')
    expect(s.getSyncState().who?.windowsUser).toBe(EMAIL)
    expect(await s.copyFromPc()).toBe(1)
    const saved = JSON.parse(cloud.file!)
    expect(saved.tasks.map((t: { title: string }) => t.title).sort()).toEqual(['only on PC', 'shared'])
    expect(saved.activity.at(-1).summary).toContain('BENCH-1')
    expect(await s.copyFromPc()).toBe(0) // nothing new the second time
  })
})
