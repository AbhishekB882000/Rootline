// Network rules (P3 §3.2): Host, Origin, CORS / PNA preflight, JSON only, token, limits.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { HOSTED, LOCAL, startAgent } from './helpers.mjs'

test('a Host other than 127.0.0.1 / localhost is refused (DNS rebinding)', async () => {
  const a = await startAgent()
  try {
    const r = await a.req('GET', '/v1/health', { host: 'evil.example:47800' })
    assert.equal(r.status, 403)
    assert.equal(r.json.error, 'bad_host')
    assert.equal((await a.req('GET', '/v1/health', { host: `localhost:${a.port}` })).status, 200)
  } finally {
    await a.done()
  }
})

test('a page that is not allowed gets 403, no CORS headers, and an audit line', async () => {
  const a = await startAgent()
  try {
    const r = await a.req('POST', '/v1/tools/bluetooth/launch', { origin: 'https://example.com' })
    assert.equal(r.status, 403)
    assert.equal(r.json.error, 'origin_not_allowed')
    assert.equal(r.headers['access-control-allow-origin'], undefined)
    assert.equal(a.procs.calls.length, 0)
    await new Promise((res) => setTimeout(res, 50))
    const lines = await a.auditLines()
    assert.ok(lines.some((l) => l.action === 'refused_origin' && l.origin === 'https://example.com'))
  } finally {
    await a.done()
  }
})

test('an allowed origin without a token gets 401 (the verify curl in P3)', async () => {
  const a = await startAgent()
  try {
    const r = await a.req('POST', '/v1/tools/bluetooth/launch', { origin: LOCAL })
    assert.equal(r.status, 401)
    assert.equal(r.json.error, 'not_paired')
    assert.ok(r.json.message && r.json.fix)
    assert.equal(r.headers['access-control-allow-origin'], LOCAL)
    assert.equal((await a.req('GET', '/v1/tools', { origin: null })).status, 401)
    assert.equal((await a.req('GET', '/v1/tools', { token: 'x'.repeat(43) })).status, 401)
  } finally {
    await a.done()
  }
})

test('preflight: allowed origin echoed with Vary, PNA header, methods, headers, max-age', async () => {
  const a = await startAgent()
  try {
    const r = await a.req('OPTIONS', '/v1/tools/dlb/launch', {
      origin: HOSTED, raw: '',
      headers: { 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Private-Network': 'true', 'Content-Type': 'text/plain' },
    })
    assert.equal(r.status, 204)
    assert.equal(r.headers['access-control-allow-origin'], HOSTED)
    assert.equal(r.headers.vary, 'Origin')
    assert.equal(r.headers['access-control-allow-private-network'], 'true')
    assert.equal(r.headers['access-control-allow-methods'], 'GET, POST, PUT')
    assert.equal(r.headers['access-control-allow-headers'], 'Content-Type, X-Rootline-Token, If-Match')
    assert.equal(r.headers['access-control-expose-headers'], 'ETag')
    assert.equal(r.headers['access-control-max-age'], '600')
  } finally {
    await a.done()
  }
})

test('a change that is not JSON gets 415 (no plain form posts)', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const r = await a.req('POST', '/v1/tools/bluetooth/launch', { token, raw: 'a=b', headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })
    assert.equal(r.status, 415)
    assert.equal(a.procs.calls.length, 0)
  } finally {
    await a.done()
  }
})

test('bodies over 1 MB get 413; unknown path 404; wrong method 405', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const big = await a.req('POST', '/v1/data-root/recheck', { token, raw: JSON.stringify({ x: 'y'.repeat(1024 * 1024 + 10) }) })
    assert.equal(big.status, 413)
    assert.equal((await a.req('GET', '/v1/nope', { token })).json.error, 'not_found')
    assert.equal((await a.req('GET', '/v1/tools/bluetooth/launch', { token })).status, 405)
  } finally {
    await a.done()
  }
})

test('health needs no token and says whether this browser is paired', async () => {
  const a = await startAgent()
  try {
    const h = await a.req('GET', '/v1/health')
    assert.equal(h.status, 200)
    assert.equal(h.json.agent, 'rootline')
    assert.equal(h.json.apiVersion, 1)
    assert.equal(h.json.version, '9.9.9-test')
    assert.equal(h.json.paired, false)
    assert.equal(h.json.dataRootSet, true)
    assert.equal(h.json.dataRootOk, true)
    const token = await a.pair()
    assert.equal((await a.req('GET', '/v1/health', { token })).json.paired, true)
  } finally {
    await a.done()
  }
})
