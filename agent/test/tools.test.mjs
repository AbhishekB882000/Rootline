// Tools: launch only by manifest id, status from run files, stop order (P3 §3.3, §3.7).
import assert from 'node:assert/strict'
import { mkdir, stat, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { startAgent } from './helpers.mjs'

async function runFile(dir, code, info) {
  await mkdir(dir, { recursive: true })
  const f = path.join(dir, `${code}.json`)
  await writeFile(f, JSON.stringify({ tool: code, ...info }))
  return f
}

test('list: installed from the launcher on disk, running from {dataRoot}\\run and %APPDATA%\\Rootline\\run', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    a.procs.alive.add(777)
    a.procs.alive.add(888)
    await runFile(path.join(a.dataRoot, 'run'), 'DLB', { pid: 777, url: 'http://127.0.0.1:5011' })
    await runFile(path.join(a.configDir, 'run'), 'BLE-ATE', { pid: 888, url: null })
    await runFile(path.join(a.configDir, 'run'), 'SERIAL', { pid: 999 }) // dead pid: not running
    const r = await a.req('GET', '/v1/tools', { token })
    assert.equal(r.status, 200)
    const byId = Object.fromEntries(r.json.tools.map((t) => [t.id, t]))
    assert.deepEqual([byId.bluetooth.installed, byId.dlb.installed, byId.serial.installed], [true, true, false])
    assert.equal(byId.dlb.running, true)
    assert.equal(byId.dlb.url, 'http://127.0.0.1:5011')
    assert.equal(byId.bluetooth.running, true)
    assert.equal(byId.bluetooth.pid, 888)
    assert.equal(byId.serial.running, false)
    assert.equal(byId.dlb.webUrl, 'http://127.0.0.1:5011') // config.json ports.dlb, running or not
    assert.equal(byId.serial.webUrl, null)
  } finally {
    await a.done()
  }
})

test('only manifest ids launch: vite.cmd, paths and unknown ids get 404 and nothing is spawned', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    for (const id of ['vite', 'node_modules%5C.bin%5Cvite.cmd', '..%2F..%2Fnode_modules%2F.bin%2Fvite.cmd', 'C%3A%5CWindows%5Csystem32%5Ccmd.exe', 'BLUETOOTH']) {
      const r = await a.req('POST', `/v1/tools/${id}/launch`, { token })
      assert.equal(r.status, 404, id)
      assert.equal(r.json.error, 'unknown_tool', id)
    }
    assert.equal(a.procs.calls.length, 0)
  } finally {
    await a.done()
  }
})

test('a manifest entry pointing outside Test_Automation is refused', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const r = await a.req('POST', '/v1/tools/escape/launch', { token })
    assert.equal(r.status, 500)
    assert.equal(r.json.error, 'manifest_invalid')
    assert.equal(a.procs.calls.length, 0)
  } finally {
    await a.done()
  }
})

test('launch: not installed 404, started with its launcher, then already_running 409 with url', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const missing = await a.req('POST', '/v1/tools/serial/launch', { token })
    assert.equal(missing.status, 404)
    assert.equal(missing.json.error, 'not_installed')

    const ok = await a.req('POST', '/v1/tools/dlb/launch', { token })
    assert.equal(ok.status, 200)
    const [[, target, pid]] = a.procs.calls
    assert.equal(ok.json.pid, pid)
    assert.equal(target, path.join(a.tad, 'DLB Tool (v2) & co', 'DLB.bat'))

    const again = await a.req('POST', '/v1/tools/dlb/launch', { token })
    assert.equal(again.status, 409)
    assert.equal(again.json.error, 'already_running')
    assert.equal(again.json.url, 'http://127.0.0.1:5011') // from config ports.dlb
    assert.equal(a.procs.calls.length, 1)
    const lines = await a.auditLines()
    assert.ok(lines.some((l) => l.action === 'launch' && l.toolId === 'dlb' && l.pid === pid))
  } finally {
    await a.done()
  }
})

test('launch does not need a data root (D6)', async () => {
  const a = await startAgent({ dataRoot: false })
  try {
    const token = await a.pair()
    assert.equal((await a.req('POST', '/v1/tools/bluetooth/launch', { token })).status, 200)
  } finally {
    await a.done()
  }
})

test('launch on another platform: 501', async () => {
  const a = await startAgent({ platform: 'linux' })
  try {
    const token = await a.pair()
    assert.equal((await a.req('POST', '/v1/tools/bluetooth/launch', { token })).status, 501)
    assert.equal(a.procs.calls.length, 0)
  } finally {
    await a.done()
  }
})

test('stop calls the shutdownUrl before taskkill, kills the launcher console, removes the run file', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const launched = (await a.req('POST', '/v1/tools/dlb/launch', { token })).json.pid
    a.procs.alive.add(5001)
    const f = await runFile(path.join(a.dataRoot, 'run'), 'DLB', { pid: 5001, url: 'http://127.0.0.1:5011', shutdownUrl: 'http://127.0.0.1:5011/api/shutdown' })
    a.procs.onShutdown = [5001]
    const r = await a.req('POST', '/v1/tools/dlb/stop', { token })
    assert.equal(r.status, 200)
    assert.deepEqual(r.json, { stopped: true, method: 'shutdown_url' })
    const after = a.procs.calls.slice(1)
    assert.deepEqual(after[0], ['shutdown', 'http://127.0.0.1:5011/api/shutdown'])
    assert.deepEqual(after.slice(1), [['kill', launched]])
    assert.equal(a.procs.alive.size, 0)
    assert.equal(await stat(f).then(() => true, () => false), false)
    assert.ok((await a.auditLines()).some((l) => l.action === 'stop' && l.toolId === 'dlb'))
  } finally {
    await a.done()
  }
})

test('stop without shutdownUrl: a close request first, then taskkill /F', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    a.procs.alive.add(6001)
    await runFile(path.join(a.configDir, 'run'), 'BLE-ATE', { pid: 6001 })
    const r = await a.req('POST', '/v1/tools/bluetooth/stop', { token })
    assert.deepEqual(r.json, { stopped: true, method: 'kill' })
    assert.deepEqual(a.procs.calls, [['close', 6001], ['kill', 6001]])

    a.procs.alive.add(6002)
    a.procs.closeWorks = true
    await runFile(path.join(a.configDir, 'run'), 'BLE-ATE', { pid: 6002 })
    const r2 = await a.req('POST', '/v1/tools/bluetooth/stop', { token })
    assert.deepEqual(r2.json, { stopped: true, method: 'close' })
  } finally {
    await a.done()
  }
})

test('stop of a tool that is not running is harmless and removes a stale run file', async () => {
  const a = await startAgent()
  try {
    const token = await a.pair()
    const f = await runFile(path.join(a.configDir, 'run'), 'BLE-ATE', { pid: 31337 })
    const r = await a.req('POST', '/v1/tools/bluetooth/stop', { token })
    assert.deepEqual(r.json, { stopped: true, method: 'not_running' })
    assert.equal(await stat(f).then(() => true, () => false), false)
    assert.equal(a.procs.calls.length, 0)
  } finally {
    await a.done()
  }
})
