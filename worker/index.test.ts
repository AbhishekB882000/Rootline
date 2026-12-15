import { describe, expect, it } from 'vitest'
import worker, { RecordsStore, type Env } from './index'
import { MemoryStorage } from './testing'

const ORIGIN = 'https://rootline.example.workers.dev'

function env(over: Partial<Env> = {}): Env {
  const storage = new MemoryStorage()
  const obj = new RecordsStore({ storage: storage as never })
  return {
    ASSETS: { fetch: async () => new Response('<html>portal</html>', { headers: { 'Content-Type': 'text/html' } }) },
    RECORDS: { idFromName: (n) => n, get: () => ({ fetch: (r) => obj.fetch(r) }) },
    DEV_USER: 'dev@example.com',
    ...over,
  }
}

const call = (e: Env, path: string, init: RequestInit = {}, base = 'http://localhost:8787') => worker.fetch(new Request(`${base}${path}`, init), e)
const put = (e: Env, text: string, ifMatch: string, origin = 'http://localhost:8787') =>
  call(e, '/api/v1/db', { method: 'PUT', body: text, headers: { 'If-Match': ifMatch, 'Content-Type': 'application/json', Origin: origin } })

describe('hosted portal Worker', () => {
  it('serves the portal for everything outside /api', async () => {
    const r = await call(env(), '/tasks')
    expect(await r.text()).toContain('portal')
  })

  it('is switched off (503) until Access is set up, except DEV_USER on localhost', async () => {
    const off = await call(env(), '/api/v1/me', {}, ORIGIN)
    expect(off.status).toBe(503)
    expect((await off.json()).error).toBe('login_not_set_up')
    const noDev = await call(env({ DEV_USER: undefined }), '/api/v1/me')
    expect(noDev.status).toBe(503)
    const dev = await call(env(), '/api/v1/me')
    expect(await dev.json()).toEqual({ user: 'dev@example.com', displayName: 'dev', role: 'admin' })
  })

  it('with Access set up, a request without a valid login is 401 (DEV_USER is ignored)', async () => {
    const e = env({ ACCESS_TEAM_DOMAIN: 'team.cloudflareaccess.com', ACCESS_AUD: 'aud' })
    const orig = globalThis.fetch
    globalThis.fetch = (async () => new Response(JSON.stringify({ keys: [] }))) as typeof fetch
    try {
      const r = await call(e, '/api/v1/db', { headers: { 'Cf-Access-Jwt-Assertion': 'a.b.c' } })
      expect(r.status).toBe(401)
      expect((await call(e, '/api/v1/db')).status).toBe(401)
    } finally {
      globalThis.fetch = orig
    }
  })

  it('saves and loads records with ETags, refusing stale saves', async () => {
    const e = env()
    expect((await call(e, '/api/v1/db')).status).toBe(404)
    const first = await put(e, '{"tasks":[]}', '*')
    expect(first.status).toBe(200)
    const etag = first.headers.get('ETag')!
    const got = await call(e, '/api/v1/db')
    expect(got.headers.get('ETag')).toBe(etag)
    expect(got.headers.get('Cache-Control')).toBe('no-store')
    expect(await got.text()).toBe('{"tasks":[]}')
    expect((await put(e, '{"tasks":[1]}', '*')).status).toBe(412)
    expect((await put(e, '{"tasks":[1]}', etag)).status).toBe(200)
  })

  it('refuses changes sent from another site', async () => {
    const e = env()
    const r = await put(e, '{}', '*', 'https://evil.example')
    expect(r.status).toBe(403)
    expect((await r.json()).error).toBe('bad_origin')
    const none = await call(e, '/api/v1/db', { method: 'PUT', body: '{}', headers: { 'If-Match': '*' } })
    expect(none.status).toBe(403)
  })

  it('enforces roles: viewers cannot save, only admins restore and edit roles', async () => {
    const storage = new MemoryStorage()
    const obj = new RecordsStore({ storage: storage as never })
    const as = (user: string): Env => ({ ...env(), DEV_USER: user, RECORDS: { idFromName: (n) => n, get: () => ({ fetch: (r) => obj.fetch(r) }) } })
    const admin = as('lead@example.com')
    expect((await (await call(admin, '/api/v1/me')).json()).role).toBe('admin')
    const tester = as('eng@example.com')
    expect((await put(tester, '{"a":1}', '*')).status).toBe(200)
    expect((await call(tester, '/api/v1/roles')).status).toBe(403)
    const set = await call(admin, '/api/v1/roles', { method: 'PUT', body: JSON.stringify({ admins: ['lead@example.com'], viewers: ['eng@example.com'] }), headers: { 'Content-Type': 'application/json', Origin: 'http://localhost:8787' } })
    expect(set.status).toBe(200)
    const viewerSave = await put(tester, '{"a":2}', '*')
    expect(viewerSave.status).toBe(403)
    expect((await viewerSave.json()).error).toBe('role_required')
    const restore = await call(tester, '/api/v1/db/restore', { method: 'POST', body: '{"from":"bak1"}', headers: { Origin: 'http://localhost:8787' } })
    expect(restore.status).toBe(403)
    expect((await (await call(admin, '/api/v1/db/backups')).json()).backups).toEqual(['backup-' + new Date().toISOString().slice(0, 10)])
  })

  it('answers unknown API paths with 404 JSON', async () => {
    const r = await call(env(), '/api/v1/nope')
    expect(r.status).toBe(404)
    expect((await r.json()).error).toBe('not_found')
    expect((await call(env(), '/api/other')).status).toBe(404)
  })
})
