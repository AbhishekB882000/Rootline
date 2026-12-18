import { afterEach, describe, expect, it } from 'vitest'
import {
  agentClient,
  AgentError,
  AgentNotRunning,
  AgentRefusedOrigin,
  AlreadyRunning,
  compareVersions,
  DataRootNotSet,
  DbConflict,
  Forbidden,
  NotPaired,
  setTransport,
} from './agentClient'

type Handler = (url: string, init: RequestInit) => Response | Promise<Response>

function useAgent(handler: Handler) {
  setTransport({ fetch: async (url, init) => handler(url, init) })
}

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

const health = (over: Record<string, unknown> = {}) => ({ agent: 'rootline', version: '1.0.0', apiVersion: 1, paired: true, user: 'D\\u', host: 'PC1', dataRootSet: true, dataRootOk: true, ...over })

afterEach(() => setTransport({ fetch: (url, init) => fetch(url, init) }))

describe('agentClient.health: the five states', () => {
  it('not running: network error', async () => {
    useAgent(() => {
      throw new TypeError('fetch failed')
    })
    expect(await agentClient.health()).toEqual({ kind: 'not_running' })
  })

  it('too old: version or API below the minimum', async () => {
    useAgent(() => json(200, health({ version: '0.9.0' })))
    expect(await agentClient.health()).toEqual({ kind: 'too_old', have: '0.9.0', need: '1.0.0-rc.1' })
    useAgent(() => json(200, health({ apiVersion: 0 })))
    expect((await agentClient.health()).kind).toBe('too_old')
  })

  it('not paired, connected, blocked (403 from the agent)', async () => {
    useAgent(() => json(200, health({ paired: false })))
    expect(await agentClient.health()).toEqual({ kind: 'not_paired', host: 'PC1', version: '1.0.0' })
    useAgent(() => json(200, health()))
    expect(await agentClient.health()).toEqual({ kind: 'connected', host: 'PC1', user: 'D\\u', version: '1.0.0', dataRootSet: true, dataRootOk: true, configErrors: [] })
    useAgent(() => json(403, { error: 'origin_not_allowed', message: 'The page may not use the agent.' }))
    expect(await agentClient.health()).toEqual({ kind: 'blocked', reason: 'The page may not use the agent.' })
  })

  it('asks the browser for the loopback address space (Local Network Access)', async () => {
    let seen: RequestInit & { targetAddressSpace?: string } = {}
    useAgent((_u, init) => {
      seen = init
      return json(200, health())
    })
    await agentClient.health()
    expect(seen.targetAddressSpace).toBe('loopback')
  })
})

describe('agentClient errors map to typed classes', () => {
  const cases: [number, Record<string, unknown>, unknown][] = [
    [401, { error: 'not_paired' }, NotPaired],
    [403, { error: 'role_required', fix: 'Ask a Rootline admin' }, Forbidden],
    [412, { error: 'data_root_not_set' }, DataRootNotSet],
    [412, { error: 'db_conflict', etag: '"abc"' }, DbConflict],
    [409, { error: 'already_running', url: 'http://127.0.0.1:5000' }, AlreadyRunning],
    [500, { error: 'internal', message: 'boom' }, AgentError],
  ]
  for (const [status, body, cls] of cases) {
    it(`${status} ${String(body.error)}`, async () => {
      useAgent(() => json(status, body))
      const err = await agentClient.launch('dlb').catch((e: unknown) => e)
      expect(err).toBeInstanceOf(cls as typeof AgentError)
      expect((err as AgentError).code).toBe(body.error)
      if (cls === AlreadyRunning) expect((err as AlreadyRunning).url).toBe('http://127.0.0.1:5000')
      if (cls === DbConflict) expect((err as DbConflict).etag).toBe('"abc"')
    })
  }

  it('a network error is AgentNotRunning with the Retry text', async () => {
    useAgent(() => {
      throw new TypeError('fetch failed')
    })
    const err = await agentClient.tools().catch((e: unknown) => e)
    expect(err).toBeInstanceOf(AgentNotRunning)
    expect((err as AgentError).message).toBe('Rootline agent not running on this PC.')
  })

  it('getDb: no_db is "none"; PUT sends If-Match and returns the new ETag', async () => {
    useAgent(() => json(404, { error: 'no_db' }))
    expect(await agentClient.getDb()).toBe('none')
    let ifMatch = ''
    useAgent((_u, init) => {
      ifMatch = new Headers(init.headers).get('If-Match') ?? ''
      return json(200, { saved: true, etag: '"new"' }, { ETag: '"new"' })
    })
    expect(await agentClient.putDb('{}', '*')).toBe('"new"')
    expect(ifMatch).toBe('*')
  })
})

describe('the agent refuses this page (its address is not in allowedOrigins)', () => {
  /** The refusal has no CORS header: a normal request fails like a network error, a no-cors one gets an opaque reply. */
  function refusingAgent() {
    const modes: (RequestMode | undefined)[] = []
    setTransport({ fetch: async (_u, init) => {
      modes.push(init.mode)
      if (init.mode === 'no-cors') return new Response(null, { status: 200 })
      throw new TypeError('Failed to fetch')
    } })
    return modes
  }

  it('health: "refused" with this page\'s address, not "not running"', async () => {
    const modes = refusingAgent()
    const s = await agentClient.health()
    expect(s.kind).toBe('refused')
    expect(modes).toEqual([undefined, 'no-cors'])
  })

  it('pairStart: an error that says the agent is running and how to fix it (no "Start agent")', async () => {
    refusingAgent()
    const err = await agentClient.pairStart().catch((e: unknown) => e)
    expect(err).toBeInstanceOf(AgentRefusedOrigin)
    expect((err as AgentError).code).toBe('origin_not_allowed')
    expect((err as Error).message).toMatch(/running, but it does not accept this page's address/)
    expect((err as Error).message).toContain('allowedOrigins')
  })

  it('nothing listening: still "not running"', async () => {
    useAgent(() => {
      throw new TypeError('Failed to fetch')
    })
    expect(await agentClient.health()).toEqual({ kind: 'not_running' })
    expect(await agentClient.pairStart().catch((e: unknown) => e)).toBeInstanceOf(AgentNotRunning)
  })
})

describe('compareVersions', () => {
  it('orders releases and pre-releases', () => {
    expect(compareVersions('1.0.0', '1.0.0-rc.1')).toBeGreaterThan(0)
    expect(compareVersions('1.0.0-rc.2', '1.0.0-rc.10')).toBeLessThan(0)
    expect(compareVersions('1.2.0', '1.10.0')).toBeLessThan(0)
    expect(compareVersions('v2.0.0', '2.0.0')).toBe(0)
  })
})
