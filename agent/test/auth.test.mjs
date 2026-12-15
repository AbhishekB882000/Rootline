// Pairing, tokens and roles (04 §3, P3 §3.4).
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { createAuth, sha256 } from '../lib/auth.mjs'
import { USER, startAgent } from './helpers.mjs'

async function authWithClock() {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'rl-auth-'))
  let t = 1_000_000
  let a = { tokens: [] }
  const codes = []
  const events = []
  const auth = createAuth({
    agentJson: () => a, saveAgentJson: async (x) => { a = x }, configDir: dir, windowsUser: USER,
    audit: async (action, d) => events.push({ action, ...d }), showCode: (c) => codes.push(c), now: () => t,
  })
  return { auth, codes, events, dir, tick: (ms) => (t += ms), done: () => rm(dir, { recursive: true, force: true }) }
}

test('pairing: token returned once, only its SHA-256 stored, first user becomes admin', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    assert.ok(token.length >= 43)
    const stored = JSON.parse(await readFile(path.join(a.configDir, 'agent.json'), 'utf8'))
    assert.equal(stored.tokens.length, 1)
    assert.equal(stored.tokens[0].hash, sha256(token))
    assert.ok(!JSON.stringify(stored).includes(token))
    const roles = JSON.parse(await readFile(path.join(a.configDir, 'roles.json'), 'utf8'))
    assert.deepEqual(roles.admins, [USER])
    const who = await a.req('GET', '/v1/whoami', { token })
    assert.equal(who.json.role, 'admin')
    assert.equal(who.json.windowsUser, USER)
    assert.ok((await a.auditLines()).some((l) => l.action === 'pair' && l.result === 'ok'))
  } finally {
    await a.done()
  }
})

test('a code works once', async () => {
  const a = await startAgent()
  try {
    await a.req('POST', '/v1/pair/start')
    const code = a.codes.at(-1)
    assert.equal((await a.req('POST', '/v1/pair/finish', { body: { code } })).status, 200)
    const again = await a.req('POST', '/v1/pair/finish', { body: { code } })
    assert.equal(again.status, 400)
    assert.equal(again.json.error, 'pair_expired')
  } finally {
    await a.done()
  }
})

test('a code expires after 2 minutes', async () => {
  const x = await authWithClock()
  try {
    await x.auth.pairStart('o')
    x.tick(2 * 60 * 1000 + 1)
    await assert.rejects(x.auth.pairFinish(x.codes[0], 'o'), { code: 'pair_expired' })
  } finally {
    await x.done()
  }
})

test('5 wrong codes lock pairing for 10 minutes', async () => {
  const x = await authWithClock()
  try {
    await x.auth.pairStart('o')
    const good = x.codes[0]
    const bad = good === '000000' ? '111111' : '000000'
    for (let i = 0; i < 4; i++) {
      await assert.rejects(x.auth.pairFinish(bad, 'o'), { code: 'pair_wrong_code' })
      x.tick(15_000) // stay under the 5/min rate limit
    }
    await assert.rejects(x.auth.pairFinish(bad, 'o'), { code: 'pair_locked' })
    x.tick(61_000)
    await assert.rejects(x.auth.pairStart('o'), { code: 'pair_locked' })
    assert.equal(x.events.filter((e) => e.action === 'pair_fail').length, 5)
    x.tick(10 * 60 * 1000)
    await x.auth.pairStart('o')
    const r = await x.auth.pairFinish(x.codes.at(-1), 'o')
    assert.ok(r.token)
  } finally {
    await x.done()
  }
})

test('pair/start is rate-limited to 5 a minute', async () => {
  const x = await authWithClock()
  try {
    for (let i = 0; i < 5; i++) await x.auth.pairStart('o')
    await assert.rejects(x.auth.pairStart('o'), { code: 'rate_limited' })
    x.tick(60_001)
    await x.auth.pairStart('o')
  } finally {
    await x.done()
  }
})

test('forget removes this token', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    assert.equal((await a.req('POST', '/v1/pair/forget', { token })).status, 200)
    assert.equal((await a.req('GET', '/v1/tools', { token })).status, 401)
    assert.ok((await a.auditLines()).some((l) => l.action === 'unpair'))
  } finally {
    await a.done()
  }
})

test('a viewer can read but gets 403 on launch', async () => {
  const a = await startAgent({ roles: { admins: ['OTHER\\boss'], viewers: [USER.toLowerCase()] } })
  try {
    const token = await a.pair()
    assert.equal((await a.req('GET', '/v1/tools', { token })).status, 200)
    const r = await a.req('POST', '/v1/tools/bluetooth/launch', { token })
    assert.equal(r.status, 403)
    assert.equal(r.json.error, 'role_required')
    assert.equal(r.json.fix, 'Ask a Rootline admin on this PC (listed in roles.json)')
    assert.equal(a.procs.calls.length, 0)
    assert.ok((await a.auditLines()).some((l) => l.action === 'role_denied'))
  } finally {
    await a.done()
  }
})

test('a tester can launch but gets 403 on the data-root pick and the DB restore', async () => {
  let picked = false
  const a = await startAgent({ roles: { admins: ['OTHER\\boss'], viewers: [] }, picker: async () => { picked = true; return null } })
  try {
    const token = await a.pair()
    assert.equal((await a.req('POST', '/v1/tools/bluetooth/launch', { token })).status, 200)
    assert.equal((await a.req('POST', '/v1/data-root/pick', { token })).status, 403)
    assert.equal((await a.req('POST', '/v1/db/restore', { token, body: { from: 'bak1' } })).status, 403)
    assert.equal(picked, false)
  } finally {
    await a.done()
  }
})

test('a damaged roles.json grants the least (viewer)', async () => {
  const x = await authWithClock()
  try {
    await writeFile(path.join(x.dir, 'roles.json'), '{not json')
    assert.equal(await x.auth.role(), 'viewer')
  } finally {
    await x.done()
  }
})

test('the fixed pairing code is honoured only with NODE_ENV=test', async () => {
  const { testCode } = await import('../lib/auth.mjs')
  assert.equal(testCode({ NODE_ENV: 'test', ROOTLINE_AGENT_TEST_CODE: '123456' }), '123456')
  assert.equal(testCode({ ROOTLINE_AGENT_TEST_CODE: '123456' }), null)
  assert.equal(testCode({ NODE_ENV: 'production', ROOTLINE_AGENT_TEST_CODE: '123456' }), null)
  assert.equal(testCode({ NODE_ENV: 'test', ROOTLINE_AGENT_TEST_CODE: '12345x' }), null)
})
