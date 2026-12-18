/**
 * The only module that talks to the Rootline agent on this PC (decision D1): the hosted portal and
 * the local one use it the same way. Every failure becomes a typed error with a message that says
 * what happened and what to do (B9).
 */
import { AGENT_URL, MIN_AGENT_API, MIN_AGENT_VERSION, STORAGE_KEYS } from '@/config'
import { readStoredText, writeStored } from '@/lib/storage'

export type AgentState =
  /** Not looked for: this browser never connected to an agent (hosted portal, shared records). */
  | { kind: 'unchecked' }
  | { kind: 'not_running' }
  | { kind: 'not_paired'; host: string; version: string }
  | { kind: 'too_old'; have: string; need: string }
  | { kind: 'blocked'; reason: string }
  /** The agent is running but refuses this page's address (not in its allowedOrigins). */
  | { kind: 'refused'; origin: string }
  | { kind: 'connected'; host: string; user: string; version: string; dataRootSet: boolean; dataRootOk: boolean; configErrors: ConfigError[] }

/** A problem in %APPDATA%\Rootline\config.json, as /v1/health reports it (B6-001). */
export interface ConfigError {
  message: string
  fix?: string
}

export type Role = 'viewer' | 'tester' | 'admin'

export interface AgentTool {
  id: string
  portalId: string | null
  code: string
  name: string
  kind: 'gui' | 'web' | 'console'
  installed: boolean
  running: boolean
  pid: number | null
  url: string | null
  /** A web tool's address from config.json ports, running or not (B9-002). */
  webUrl: string | null
}

export interface DataRootStatus {
  path: string | null
  set: boolean
  ok: boolean
  reason: string | null
  fix?: string
}

export interface SessionEntry {
  id: string
  tool: string
  device: string
  stem?: string
  start: string
  end?: string
  status: string
  dir: string
}

export interface WhoAmI {
  windowsUser: string
  displayName: string
  role: Role
}

/** The error body every agent endpoint uses. */
interface ErrorBody {
  error?: string
  message?: string
  fix?: string
  [k: string]: unknown
}

export class AgentError extends Error {
  readonly code: string
  readonly status: number
  readonly fix: string
  readonly body: ErrorBody
  constructor(status: number, body: ErrorBody, fallback: string) {
    super(body.message || fallback)
    this.name = 'AgentError'
    this.status = status
    this.code = body.error || 'error'
    this.fix = body.fix || ''
    this.body = body
  }
}

/** The agent isn't answering on this PC (network error or timeout). */
export class AgentNotRunning extends AgentError {
  constructor() {
    super(0, { error: 'not_running', fix: 'Click "Start agent", or open Rootline Agent from the Start menu.' }, 'Rootline agent not running on this PC.')
    this.name = 'AgentNotRunning'
  }
}
/** This page's address, as the agent sees it (the Origin header). */
export function pageOrigin(): string {
  return typeof location !== 'undefined' ? location.origin : 'this page'
}

/** What to tell the user when the agent refuses this page's address. */
export function refusedMessage(origin: string): string {
  return `The Rootline Agent on this PC is running, but it does not accept this page's address (${origin}). Open Rootline from one of the addresses listed under "Portals" in the agent window, or ask the PC owner to add ${origin} to allowedOrigins in %APPDATA%\\Rootline\\agent.json and restart the agent.`
}

/** The agent answers, but not to this page: its refusal has no CORS header, so the page sees only a network error. */
export class AgentRefusedOrigin extends AgentError {
  constructor(origin: string) {
    super(403, { error: 'origin_not_allowed' }, refusedMessage(origin))
    this.name = 'AgentRefusedOrigin'
  }
}
export class NotPaired extends AgentError {
  constructor(body: ErrorBody) {
    super(401, body, 'This browser is not connected to the Rootline agent on this PC.')
    this.name = 'NotPaired'
  }
}
export class Forbidden extends AgentError {
  constructor(body: ErrorBody) {
    super(403, body, 'Not allowed.')
    this.name = 'Forbidden'
  }
}
export class DataRootNotSet extends AgentError {
  constructor(body: ErrorBody) {
    super(412, body, 'No data folder is set on this PC yet.')
    this.name = 'DataRootNotSet'
  }
}
export class DbConflict extends AgentError {
  readonly etag: string | null
  constructor(body: ErrorBody) {
    super(412, body, 'The records were changed in another tab or window.')
    this.name = 'DbConflict'
    this.etag = typeof body.etag === 'string' ? body.etag : null
  }
}
export class AlreadyRunning extends AgentError {
  readonly url: string | null
  constructor(body: ErrorBody) {
    super(409, body, 'Already running.')
    this.name = 'AlreadyRunning'
    this.url = typeof body.url === 'string' ? body.url : null
  }
}
export class AgentTooOld extends AgentError {
  constructor(have: string, need: string) {
    super(0, { error: 'too_old', fix: `Update the Rootline agent (have v${have}, need ≥ v${need}).` }, `The Rootline agent on this PC is too old (v${have}).`)
    this.name = 'AgentTooOld'
  }
}

// ------------------------------------------------------------------ version compare

/** semver compare (major.minor.patch, then a pre-release sorts before its release). */
export function compareVersions(a: string, b: string): number {
  const parse = (v: string) => {
    const [core, pre = ''] = v.trim().replace(/^v/, '').split('-', 2)
    const nums = core.split('.').map((n) => Number.parseInt(n, 10) || 0)
    return { nums: [nums[0] ?? 0, nums[1] ?? 0, nums[2] ?? 0], pre }
  }
  const x = parse(a)
  const y = parse(b)
  for (let i = 0; i < 3; i++) if (x.nums[i] !== y.nums[i]) return x.nums[i] - y.nums[i]
  if (x.pre === y.pre) return 0
  if (!x.pre) return 1
  if (!y.pre) return -1
  const xp = x.pre.split('.')
  const yp = y.pre.split('.')
  for (let i = 0; i < Math.max(xp.length, yp.length); i++) {
    if (xp[i] === undefined) return -1
    if (yp[i] === undefined) return 1
    const xn = Number(xp[i])
    const yn = Number(yp[i])
    if (!Number.isNaN(xn) && !Number.isNaN(yn)) {
      if (xn !== yn) return xn - yn
    } else if (xp[i] !== yp[i]) return xp[i] < yp[i] ? -1 : 1
  }
  return 0
}

// ------------------------------------------------------------------ token

const TOKEN_KEY = STORAGE_KEYS.agent

export function getToken(): string {
  return readStoredText(TOKEN_KEY)
}

function setToken(token: string): void {
  if (token) writeStored(TOKEN_KEY, token)
  else {
    try {
      localStorage.removeItem(TOKEN_KEY)
    } catch {
      /* storage blocked: nothing to remove */
    }
  }
}

// ------------------------------------------------------------------ transport

/** Chrome's Local Network Access: tell the browser this request goes to this PC (loopback). */
type LnaInit = RequestInit & { targetAddressSpace?: 'loopback' }

export interface Transport {
  fetch: (url: string, init: LnaInit) => Promise<Response>
}

let transport: Transport = { fetch: (url, init) => fetch(url, init) }

/** Tests replace the network. */
export function setTransport(t: Transport): void {
  transport = t
}

interface CallOptions {
  method?: 'GET' | 'POST' | 'PUT'
  body?: unknown
  rawBody?: string
  timeoutMs?: number
  headers?: Record<string, string>
}

async function call(path: string, { method = 'GET', body, rawBody, timeoutMs = 10_000, headers = {} }: CallOptions = {}): Promise<Response> {
  const token = getToken()
  const init: LnaInit = {
    method,
    headers: {
      ...(method !== 'GET' ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { 'X-Rootline-Token': token } : {}),
      ...headers,
    },
    body: method === 'GET' ? undefined : (rawBody ?? JSON.stringify(body ?? {})),
    signal: AbortSignal.timeout(timeoutMs),
    targetAddressSpace: 'loopback',
    cache: 'no-store',
  }
  try {
    return await transport.fetch(`${AGENT_URL}${path}`, init)
  } catch (err) {
    if (!isTimeout(err) && (await agentListening())) throw new AgentRefusedOrigin(pageOrigin())
    throw new AgentNotRunning()
  }
}

function isTimeout(err: unknown): boolean {
  return err instanceof DOMException && (err.name === 'TimeoutError' || err.name === 'AbortError')
}

/**
 * Is anything answering on the agent's port? A no-cors request gets an opaque reply even when the
 * agent refuses this page, and a network error only when nothing listens. Used after a request
 * failed, to tell "refused this page" from "not running" (the refusal itself can't be read).
 */
async function agentListening(): Promise<boolean> {
  try {
    await transport.fetch(`${AGENT_URL}/v1/health`, { mode: 'no-cors', signal: AbortSignal.timeout(2000), targetAddressSpace: 'loopback', cache: 'no-store' })
    return true
  } catch {
    return false
  }
}

async function errorFrom(res: Response): Promise<AgentError> {
  const body = (await res.json().catch(() => ({}))) as ErrorBody
  if (res.status === 401) return new NotPaired(body)
  if (res.status === 403) return new Forbidden(body)
  if (res.status === 412 && body.error === 'db_conflict') return new DbConflict(body)
  if (res.status === 412 && body.error === 'data_root_not_set') return new DataRootNotSet(body)
  if (res.status === 409 && body.error === 'already_running') return new AlreadyRunning(body)
  return new AgentError(res.status, body, `The Rootline agent answered ${res.status}.`)
}

async function json<T>(path: string, opts?: CallOptions): Promise<T> {
  const res = await call(path, opts)
  if (!res.ok) throw await errorFrom(res)
  return (res.status === 204 ? null : await res.json()) as T
}

// ------------------------------------------------------------------ API

interface Health {
  agent: string
  version: string
  apiVersion: number
  paired: boolean
  user: string
  host: string
  dataRootSet: boolean
  dataRootOk: boolean
  configErrors?: ConfigError[]
}

export const agentClient = {
  /** Never throws: the state the UI shows (connection chip, read-only mode). */
  async health(): Promise<AgentState> {
    let res: Response
    try {
      res = await transport.fetch(`${AGENT_URL}/v1/health`, {
        headers: getToken() ? { 'X-Rootline-Token': getToken() } : {},
        signal: AbortSignal.timeout(3000),
        targetAddressSpace: 'loopback',
        cache: 'no-store',
      } as LnaInit)
    } catch (err) {
      // A TypeError right away (not a timeout) on an https page is what a blocked Local Network
      // Access prompt or Safari's mixed-content block looks like; a timeout means nothing answers.
      const timedOut = isTimeout(err)
      if (!timedOut && (await agentListening())) return { kind: 'refused', origin: pageOrigin() }
      if (!timedOut && typeof location !== 'undefined' && location.protocol === 'https:' && isBlockingBrowser()) {
        return { kind: 'blocked', reason: 'This browser blocks pages on the internet from reaching this PC.' }
      }
      return { kind: 'not_running' }
    }
    if (res.status === 403) {
      const body = (await res.json().catch(() => ({}))) as ErrorBody
      return { kind: 'blocked', reason: body.message || 'The agent refused this page.' }
    }
    const h = (await res.json().catch(() => null)) as Health | null
    if (!h || h.agent !== 'rootline') return { kind: 'not_running' }
    if (h.apiVersion < MIN_AGENT_API || compareVersions(h.version, MIN_AGENT_VERSION) < 0) return { kind: 'too_old', have: h.version, need: MIN_AGENT_VERSION }
    if (!h.paired) return { kind: 'not_paired', host: h.host, version: h.version }
    return { kind: 'connected', host: h.host, user: h.user, version: h.version, dataRootSet: h.dataRootSet, dataRootOk: h.dataRootOk, configErrors: h.configErrors ?? [] }
  },

  pairStart(): Promise<{ expiresInS: number }> {
    return json('/v1/pair/start', { method: 'POST' })
  },

  async pairFinish(code: string): Promise<{ user: string; role: Role }> {
    const r = await json<{ token: string; user: string; role: Role }>('/v1/pair/finish', { method: 'POST', body: { code: code.replace(/\s+/g, '') } })
    setToken(r.token)
    return { user: r.user, role: r.role }
  },

  /** Removes this browser's token on the agent and here. Local removal happens even if the agent is gone. */
  async unpair(): Promise<void> {
    try {
      await json('/v1/pair/forget', { method: 'POST' })
    } finally {
      setToken('')
    }
  },

  whoami(): Promise<WhoAmI> {
    return json('/v1/whoami', { timeoutMs: 3000 })
  },

  async tools(): Promise<AgentTool[]> {
    return (await json<{ tools: AgentTool[] }>('/v1/tools')).tools
  },

  launch(id: string): Promise<{ pid: number }> {
    return json(`/v1/tools/${encodeURIComponent(id)}/launch`, { method: 'POST' })
  },

  stop(id: string): Promise<{ stopped: boolean; method: string }> {
    return json(`/v1/tools/${encodeURIComponent(id)}/stop`, { method: 'POST', timeoutMs: 30_000 })
  },

  dataRoot(): Promise<DataRootStatus> {
    return json('/v1/data-root')
  },

  /** null = the user cancelled the folder dialog. The dialog may stay open for minutes. */
  pickDataRoot(): Promise<DataRootStatus | null> {
    return json('/v1/data-root/pick', { method: 'POST', timeoutMs: 6 * 60_000 })
  },

  recheckDataRoot(): Promise<DataRootStatus> {
    return json('/v1/data-root/recheck', { method: 'POST' })
  },

  async sessions(limit = 2): Promise<SessionEntry[]> {
    return (await json<{ sessions: SessionEntry[] }>(`/v1/sessions?limit=${limit}`)).sessions
  },

  openSession(id: string): Promise<{ opened: boolean }> {
    return json(`/v1/sessions/${encodeURIComponent(id)}/open`, { method: 'POST' })
  },

  /** 'none' = no records on this PC yet. A damaged file throws AgentError 'db_corrupt' with body.backups. */
  async getDb(): Promise<{ db: unknown; etag: string } | 'none'> {
    const res = await call('/v1/db', { timeoutMs: 15_000 })
    if (res.status === 404) {
      const body = (await res.clone().json().catch(() => ({}))) as ErrorBody
      if (body.error === 'no_db') return 'none'
    }
    if (!res.ok) throw await errorFrom(res)
    const etag = res.headers.get('ETag')
    if (!etag) throw new AgentError(500, { error: 'no_etag', fix: 'Update the Rootline agent.' }, 'The agent sent records without an ETag.')
    return { db: await res.json(), etag }
  },

  /** Saves the records; etag '*' creates the file. Returns the new ETag. */
  async putDb(text: string, etag: string): Promise<string> {
    const res = await call('/v1/db', { method: 'PUT', rawBody: text, headers: { 'If-Match': etag }, timeoutMs: 15_000 })
    if (!res.ok) throw await errorFrom(res)
    return res.headers.get('ETag') ?? ((await res.json()) as { etag: string }).etag
  },

  async restoreDb(from: string): Promise<string> {
    const r = await json<{ etag: string }>('/v1/db/restore', { method: 'POST', body: { from } })
    return r.etag
  },
}

/** Safari (and iOS browsers, which are all WebKit) block https pages from calling http://127.0.0.1. */
function isBlockingBrowser(): boolean {
  if (typeof navigator === 'undefined') return false
  const ua = navigator.userAgent
  return /Safari\//.test(ua) && !/Chrome\/|Chromium\/|Edg\/|Firefox\//.test(ua)
    ? true
    : // Chromium/Firefox: a refused Local Network Access permission also fails fast. We can't tell it
      // apart from "agent not running" reliably, so say "blocked" only when the permission says so.
      lnaDenied
}

let lnaDenied = false
/** Asks the Permissions API (Chrome 142+) whether local network access was refused for this site. */
export async function refreshLnaPermission(): Promise<void> {
  try {
    const perms = (navigator as Navigator & { permissions?: Permissions }).permissions
    if (!perms) return
    for (const name of ['loopback-network', 'local-network-access', 'local-network']) {
      try {
        const s = await perms.query({ name } as unknown as PermissionDescriptor)
        lnaDenied = s.state === 'denied'
        return
      } catch {
        /* this browser doesn't know that permission name: try the next */
      }
    }
  } catch {
    /* no Permissions API */
  }
}
