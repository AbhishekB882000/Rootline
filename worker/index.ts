/**
 * The hosted portal on Cloudflare Workers: the built portal (static assets) plus the shared records
 * API under /api/v1. The records live in one Durable Object (RecordsStore, store.ts); who may read
 * and change them comes from the Cloudflare Access login (access.ts) and the roles kept with them.
 *
 *   GET  /api/v1/me            who you are and your role
 *   GET  /api/v1/db            the records (ETag); 404 no_db before the first save
 *   PUT  /api/v1/db            save (If-Match: the ETag you loaded, or * for the first save)
 *   GET  /api/v1/db/backups    bak1..3 and backup-YYYY-MM-DD
 *   POST /api/v1/db/restore    { from } admin
 *   GET  /api/v1/roles         admin
 *   PUT  /api/v1/roles         { admins, viewers } admin
 *
 * Tools still run through the Rootline agent on each PC; this API never reaches a PC.
 */
import { createVerifier } from './access'
import { createStore, StoreError, type KV, type Role } from './store'

// ------------------------------------------------------------------ the few Workers types used

interface DurableObjectStorageLike {
  get<T>(key: string): Promise<T | undefined>
  get<T>(keys: string[]): Promise<Map<string, T>>
  put(entries: Record<string, unknown>): Promise<void>
  delete(keys: string[]): Promise<number>
  transaction<T>(fn: (txn: DurableObjectStorageLike) => Promise<T>): Promise<T>
}
interface DurableObjectStateLike {
  storage: DurableObjectStorageLike
}
interface DurableObjectStubLike {
  fetch(request: Request): Promise<Response>
}
interface DurableObjectNamespaceLike {
  idFromName(name: string): unknown
  get(id: unknown): DurableObjectStubLike
}
export interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> }
  RECORDS: DurableObjectNamespaceLike
  /** The Access team domain, e.g. myteam.cloudflareaccess.com. Empty = login not set up. */
  ACCESS_TEAM_DOMAIN?: string
  /** The Access application's AUD tag. */
  ACCESS_AUD?: string
  /** `wrangler dev` only: the user to act as on localhost when Access is not set up. */
  DEV_USER?: string
}

// ------------------------------------------------------------------ responses

const API_HEADERS = {
  'Content-Type': 'application/json; charset=utf-8',
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
  'Referrer-Policy': 'same-origin',
}

function reply(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : typeof body === 'string' ? body : JSON.stringify(body), { status, headers: { ...API_HEADERS, ...headers } })
}

function problem(status: number, error: string, message: string, fix: string, extra: Record<string, unknown> = {}): Response {
  return reply(status, { error, message, fix, ...extra })
}

// ------------------------------------------------------------------ the Worker

let verifier: { key: string; verify: ReturnType<typeof createVerifier> } | null = null

function isLocalDev(url: URL): boolean {
  return url.hostname === 'localhost' || url.hostname === '127.0.0.1'
}

async function signedInUser(request: Request, env: Env, url: URL): Promise<string | Response> {
  const team = env.ACCESS_TEAM_DOMAIN?.trim()
  const aud = env.ACCESS_AUD?.trim()
  if (!team || !aud) {
    if (env.DEV_USER && isLocalDev(url)) return env.DEV_USER.toLowerCase()
    return problem(503, 'login_not_set_up', 'Shared records are switched off until the Cloudflare Access login is set up for this site.',
      'An admin turns on Cloudflare Access for the Worker and sets ACCESS_TEAM_DOMAIN and ACCESS_AUD (docs/RUNBOOK.md).')
  }
  const key = `${team}|${aud}`
  if (verifier?.key !== key) verifier = { key, verify: createVerifier({ teamDomain: team, aud }) }
  let user: string | null
  try {
    user = await verifier.verify(request.headers.get('Cf-Access-Jwt-Assertion'))
  } catch {
    return problem(503, 'login_check_failed', 'The sign-in could not be checked right now.', 'Try again in a minute.')
  }
  if (!user) return problem(401, 'not_signed_in', 'You are not signed in to Rootline.', 'Reload the page to sign in again.')
  return user
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url)
    if (!url.pathname.startsWith('/api/')) return env.ASSETS.fetch(request)
    if (!url.pathname.startsWith('/api/v1/')) return problem(404, 'not_found', `${url.pathname} is not a Rootline API endpoint.`, 'Use /api/v1/.')

    const user = await signedInUser(request, env, url)
    if (user instanceof Response) return user

    // Changes only from the portal's own pages (another site can't make a signed-in browser save).
    if (request.method !== 'GET' && request.method !== 'HEAD' && request.headers.get('Origin') !== url.origin) {
      return problem(403, 'bad_origin', 'Changes are accepted only from the Rootline portal itself.', 'Open the portal at its own address.')
    }

    const headers = new Headers({ 'X-Rootline-User': user })
    for (const h of ['Content-Type', 'If-Match']) {
      const v = request.headers.get(h)
      if (v) headers.set(h, v)
    }
    const inner = new Request(`https://records${url.pathname.slice('/api/v1'.length)}`, {
      method: request.method,
      headers,
      body: request.method === 'GET' || request.method === 'HEAD' ? undefined : await request.text(),
    })
    const stub = env.RECORDS.get(env.RECORDS.idFromName('records'))
    return stub.fetch(inner)
  },
}

// ------------------------------------------------------------------ the Durable Object

function kvOver(storage: DurableObjectStorageLike): KV {
  let target = storage
  return {
    get: (key) => target.get(key),
    getMany: (keys) => target.get(keys),
    put: (entries) => target.put(entries),
    delete: async (keys) => {
      await target.delete(keys)
    },
    transaction: (fn) =>
      storage.transaction(async (txn) => {
        target = txn
        try {
          return await fn()
        } finally {
          target = storage
        }
      }),
  }
}

const RANK: Record<Role, number> = { viewer: 0, tester: 1, admin: 2 }

async function body(request: Request): Promise<unknown> {
  try {
    return await request.json()
  } catch {
    throw new StoreError(400, 'bad_json', 'The request body is not valid JSON.', 'Send JSON.')
  }
}

export class RecordsStore {
  private readonly store

  constructor(state: DurableObjectStateLike) {
    this.store = createStore(kvOver(state.storage))
  }

  async fetch(request: Request): Promise<Response> {
    const user = request.headers.get('X-Rootline-User') ?? ''
    const path = new URL(request.url).pathname
    const m = request.method
    try {
      const role = await this.store.role(user)
      const need = (r: Role) => {
        if (RANK[role] < RANK[r]) {
          throw new StoreError(403, 'role_required', `This needs the ${r} role; ${user} is ${role === 'admin' ? 'an' : 'a'} ${role}.`, 'Ask a Rootline admin (Settings → People and roles).')
        }
      }
      if (m === 'GET' && path === '/me') return reply(200, { user, displayName: user.split('@')[0], role })
      if (m === 'GET' && path === '/db') {
        const { text, etag } = await this.store.get()
        return reply(200, text, { ETag: etag })
      }
      if (m === 'PUT' && path === '/db') {
        need('tester')
        const etag = await this.store.put(await request.text(), request.headers.get('If-Match'), { mayDeleteKnowledge: role === 'admin' })
        return reply(200, { etag }, { ETag: etag })
      }
      if (m === 'GET' && path === '/db/backups') return reply(200, { backups: await this.store.backups() })
      if (m === 'POST' && path === '/db/restore') {
        need('admin')
        const { from } = ((await body(request)) ?? {}) as { from?: unknown }
        return reply(200, { etag: await this.store.restore(from), from })
      }
      if (m === 'GET' && path === '/roles') {
        need('admin')
        return reply(200, await this.store.roles())
      }
      if (m === 'PUT' && path === '/roles') {
        need('admin')
        return reply(200, await this.store.setRoles(await body(request), user))
      }
      return problem(404, 'not_found', `${m} /api/v1${path} is not a Rootline API endpoint.`, 'Check the portal version.')
    } catch (err) {
      if (err instanceof StoreError) return problem(err.status, err.code, err.message, err.fix, err.extra)
      return problem(500, 'server_error', 'The shared records could not be read or saved.', 'Try again; if it keeps failing, export a backup and tell an admin.')
    }
  }
}
