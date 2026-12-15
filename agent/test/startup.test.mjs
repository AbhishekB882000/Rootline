// Start-up (P3 §3.2, §3.6): loopback only, a busy port is an error (never another port),
// agent.json created on the first run, and the agent can't be reached from the LAN.
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { createServer, request } from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { agentJsonProblem, allowedOrigins, isLoopback, loadAgentJson } from '../lib/config.mjs'
import { startAgent } from './helpers.mjs'

const AGENT = fileURLToPath(new URL('../agent.mjs', import.meta.url))

function runAgent(env) {
  return new Promise((resolve) => {
    const child = execFile(process.execPath, [AGENT], { env: { ...process.env, ...env }, timeout: 15_000 }, (err, stdout, stderr) => {
      resolve({ code: err ? (err.code ?? 1) : 0, stdout, stderr })
    })
    child.stdin?.end()
  })
}

async function tempConfig(agentJson, config) {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'rl-start-'))
  await writeFile(path.join(dir, 'config.json'), JSON.stringify(config))
  await writeFile(path.join(dir, 'agent.json'), JSON.stringify(agentJson))
  return dir
}

const TAD = fileURLToPath(new URL('../../Test_Automation', import.meta.url))

test('only loopback addresses can be bound', () => {
  assert.ok(isLoopback('127.0.0.1'))
  assert.ok(isLoopback('::1'))
  for (const bad of ['0.0.0.0', '::', '192.168.1.5', 'localhost', '']) assert.equal(isLoopback(bad), false, bad)
  assert.match(agentJsonProblem({ bind: '0.0.0.0', hostedOrigin: null, testAutomationDir: TAD, tokens: [] }), /not a loopback/)
})

test('a non-loopback bind in agent.json: the agent refuses to start (exit 1)', async () => {
  const dir = await tempConfig({ schemaVersion: 1, bind: '0.0.0.0', hostedOrigin: null, testAutomationDir: TAD, tokens: [] }, { schemaVersion: 1, ports: { agent: 47999 } })
  try {
    const r = await runAgent({ ROOTLINE_CONFIG_DIR: dir })
    assert.notEqual(r.code, 0)
    assert.match(r.stderr, /not a loopback address/)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
})

test('a busy port: the message names the port and what to change, exit non-zero, no other port', async () => {
  const blocker = createServer()
  await new Promise((res) => blocker.listen(0, '127.0.0.1', res))
  const port = blocker.address().port
  const dir = await tempConfig({ schemaVersion: 1, bind: '127.0.0.1', hostedOrigin: null, testAutomationDir: TAD, tokens: [] }, { schemaVersion: 1, ports: { agent: port } })
  try {
    const r = await runAgent({ ROOTLINE_CONFIG_DIR: dir })
    assert.notEqual(r.code, 0)
    assert.match(r.stderr, new RegExp(`Port ${port} is used by .+\\. Close it, or set "ports.agent"`))
    if (process.platform === 'win32') assert.match(r.stderr, /node(\.exe)? \(pid \d+\)/i)
  } finally {
    blocker.close()
    await rm(dir, { recursive: true, force: true })
  }
})

test('started again while a Rootline agent runs (Start agent link, autostart): leaves quietly, exit 0', async () => {
  const running = createServer((req, res) => {
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify(req.url === '/v1/health' ? { agent: 'rootline' } : {}))
  })
  await new Promise((res) => running.listen(0, '127.0.0.1', res))
  const port = running.address().port
  const dir = await tempConfig({ schemaVersion: 1, bind: '127.0.0.1', hostedOrigin: null, testAutomationDir: TAD, tokens: [] }, { schemaVersion: 1, ports: { agent: port } })
  try {
    const r = await runAgent({ ROOTLINE_CONFIG_DIR: dir })
    assert.equal(r.code, 0, r.stderr)
    assert.match(r.stdout, new RegExp(`already running on port ${port}`))
  } finally {
    running.close()
    await rm(dir, { recursive: true, force: true })
  }
})

test('first run: agent.json is created from defaults.json, with ..\\Test_Automation and 127.0.0.1', async () => {
  const base = await mkdtemp(path.join(os.tmpdir(), 'rl-first-'))
  try {
    const agentDir = path.join(base, 'Rootline é', 'agent')
    const tad = path.join(base, 'Rootline é', 'Test_Automation')
    await mkdir(agentDir, { recursive: true })
    await mkdir(tad, { recursive: true })
    await writeFile(path.join(tad, 'tools.json'), '{"schemaVersion":1,"tools":[]}')
    await writeFile(path.join(agentDir, 'defaults.json'), JSON.stringify({ hostedOrigin: 'https://rootline.example.com' }))
    const cfgDir = path.join(base, 'cfg')
    const a = await loadAgentJson(cfgDir, { agentDir })
    assert.equal(a.bind, '127.0.0.1')
    assert.equal(a.testAutomationDir, tad)
    assert.deepEqual(allowedOrigins(a), ['https://rootline.example.com', 'http://localhost:5173', 'http://127.0.0.1:5173'])
    assert.deepEqual(JSON.parse(await readFile(path.join(cfgDir, 'agent.json'), 'utf8')), a)

    // No Test_Automation next to the agent: asked with the folder dialog; cancel is an error.
    const lonely = path.join(base, 'lonely', 'agent')
    await mkdir(lonely, { recursive: true })
    await assert.rejects(loadAgentJson(path.join(base, 'cfg2'), { agentDir: lonely, askFolder: async () => null }), { code: 'no_test_automation' })
    const picked = await loadAgentJson(path.join(base, 'cfg3'), { agentDir: lonely, askFolder: async () => tad })
    assert.equal(picked.testAutomationDir, tad)
    assert.equal(picked.hostedOrigin, null)
    assert.deepEqual(allowedOrigins(picked), ['http://localhost:5173', 'http://127.0.0.1:5173'])
  } finally {
    await rm(base, { recursive: true, force: true })
  }
})

test('the agent listens on 127.0.0.1 only: a LAN address of this PC is refused', async () => {
  const a = await startAgent()
  try {
    assert.equal(a.agent.server.address().address, '127.0.0.1')
    const lan = Object.values(os.networkInterfaces()).flat().find((i) => i && i.family === 'IPv4' && !i.internal)
    if (!lan) return // no network adapter on this machine: nothing more to check
    const err = await new Promise((resolve) => {
      const r = request({ host: lan.address, port: a.port, path: '/v1/health', timeout: 3000 }, () => resolve(null))
      r.on('error', resolve)
      r.on('timeout', () => r.destroy(Object.assign(new Error('timeout'), { code: 'ETIMEDOUT' })))
      r.end()
    })
    assert.ok(err, 'connected through the LAN address')
    assert.ok(['ECONNREFUSED', 'ETIMEDOUT', 'EHOSTUNREACH'].includes(err.code), err.code)
  } finally {
    await a.done()
  }
})
