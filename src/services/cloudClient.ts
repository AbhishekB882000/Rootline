/**
 * The shared records of the hosted portal (worker/index.ts, /api/v1 on the portal's own origin),
 * behind the Cloudflare Access login. The same contract as the agent's /v1/db, so storeSync uses
 * either one; errors are the same typed errors (AgentError, DbConflict) with a message and a fix.
 */
import { RECORDS_API } from '@/config'
import { AgentError, DbConflict, type Role } from './agentClient'

export interface CloudUser {
  user: string
  displayName: string
  role: Role
}

export interface Roles {
  admins: string[]
  viewers: string[]
}

interface ErrorBody {
  error?: string
  message?: string
  fix?: string
  [k: string]: unknown
}

type Fetch = (url: string, init: RequestInit) => Promise<Response>
let doFetch: Fetch = (url, init) => fetch(url, init)

/** Tests replace the network. */
export function setCloudFetch(f: Fetch): void {
  doFetch = f
}

const SIGNED_OUT: ErrorBody = { error: 'not_signed_in', message: 'Your Rootline sign-in has expired.', fix: 'Reload the page to sign in again.' }

async function call(path: string, init: RequestInit & { timeoutMs?: number } = {}): Promise<Response> {
  const { timeoutMs = 15_000, ...rest } = init
  let res: Response
  try {
    res = await doFetch(`${RECORDS_API}${path}`, {
      ...rest,
      credentials: 'same-origin',
      cache: 'no-store',
      // An expired Access session answers with a redirect to the login page: don't follow it.
      redirect: 'manual',
      signal: AbortSignal.timeout(timeoutMs),
    })
  } catch {
    throw new AgentError(0, { error: 'cloud_unreachable', fix: 'Check the internet connection, then click Retry. If it keeps failing, reload the page (you may need to sign in again).' }, 'The shared records can’t be reached.')
  }
  if (res.type === 'opaqueredirect' || (res.status >= 300 && res.status < 400)) throw new AgentError(401, SIGNED_OUT, SIGNED_OUT.message!)
  return res
}

async function errorFrom(res: Response): Promise<AgentError> {
  const body = (await res.json().catch(() => ({}))) as ErrorBody
  if (res.status === 412 && body.error === 'db_conflict') return new DbConflict(body)
  return new AgentError(res.status, body, `The shared records answered ${res.status}.`)
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await call(path, init)
  if (!res.ok) throw await errorFrom(res)
  return (await res.json()) as T
}

const send = (method: 'POST' | 'PUT', body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const cloudClient = {
  /** Who is signed in, and their role for the shared records. */
  me(): Promise<CloudUser> {
    return json('/me')
  },

  /** 'none' = no shared records yet. Damaged records throw AgentError 'db_corrupt' with body.backups. */
  async getDb(): Promise<{ db: unknown; etag: string } | 'none'> {
    const res = await call('/db', { timeoutMs: 30_000 })
    if (res.status === 404) {
      const body = (await res.clone().json().catch(() => ({}))) as ErrorBody
      if (body.error === 'no_db') return 'none'
    }
    if (!res.ok) throw await errorFrom(res)
    const etag = res.headers.get('ETag')
    if (!etag) throw new AgentError(500, { error: 'no_etag', fix: 'Reload the page.' }, 'The shared records came without an ETag.')
    return { db: await res.json(), etag }
  },

  /** Saves the records; etag '*' creates them. Returns the new ETag. */
  async putDb(text: string, etag: string): Promise<string> {
    const res = await call('/db', { method: 'PUT', headers: { 'Content-Type': 'application/json', 'If-Match': etag }, body: text, timeoutMs: 30_000 })
    if (!res.ok) throw await errorFrom(res)
    return res.headers.get('ETag') ?? ((await res.json()) as { etag: string }).etag
  },

  async backups(): Promise<string[]> {
    return (await json<{ backups: string[] }>('/db/backups')).backups
  },

  async restoreDb(from: string): Promise<string> {
    return (await json<{ etag: string }>('/db/restore', send('POST', { from }))).etag
  },

  roles(): Promise<Roles> {
    return json('/roles')
  },

  setRoles(roles: Roles & { removeSelf?: boolean }): Promise<Roles> {
    return json('/roles', send('PUT', roles))
  },
}
