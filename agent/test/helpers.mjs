// Test helpers: a private Rootline config, data root and Test_Automation folder per test
// (never %APPDATA%\Rootline), a fake process layer, and a raw HTTP client that can set Host.
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { createAgent } from '../agent.mjs'

export const USER = 'TESTDOM\\tester1'
export const LOCAL = 'http://localhost:5173'
export const HOSTED = 'https://rootline.example.com'

export const MANIFEST = {
  schemaVersion: 1,
  tools: [
    { id: 'bluetooth', portalId: 'tool-ble', code: 'BLE-ATE', name: 'Bluetooth ATE', folder: 'Bluetooth', launcher: 'Bluetooth.bat', kind: 'gui', webPort: null },
    { id: 'dlb', portalId: 'tool-dlb', code: 'DLB', name: 'DLB Monitor', folder: 'DLB Tool (v2) & co', launcher: 'DLB.bat', kind: 'web', webPort: 'dlb' },
    { id: 'serial', portalId: 'tool-serial', code: 'SERIAL', name: 'Serial', folder: 'Serial', launcher: 'Serial.bat', kind: 'gui', webPort: null },
    { id: 'escape', portalId: 'x', code: 'ESC', name: 'Escape', folder: '..', launcher: 'evil.bat', kind: 'gui', webPort: null },
  ],
}

/** A fake process table: spawn/kill/pidAlive/shutdown record what the agent asked for. */
export function fakeProcs() {
  const alive = new Set()
  const calls = []
  let next = 4000
  const procs = {
    /** taskkill without /F closes the process (a GUI tool that handles WM_CLOSE). */
    closeWorks: false,
    /** pids that exit when the tool's shutdownUrl is called. */
    onShutdown: [],
    alive,
    calls,
    spawn: async (target) => {
      const pid = next++
      alive.add(pid)
      calls.push(['spawn', target, pid])
      return pid
    },
    kill: async (pid, { force }) => {
      calls.push([force ? 'kill' : 'close', pid])
      if (force || procs.closeWorks) alive.delete(pid)
      return force || procs.closeWorks
    },
    shutdown: async (url) => {
      calls.push(['shutdown', url])
      for (const pid of procs.onShutdown) alive.delete(pid)
      return true
    },
    pidAlive: (pid) => alive.has(pid),
    sleep: async () => {},
    graceMs: 50,
  }
  return procs
}

/**
 * Starts an agent on an ephemeral port. Returns helpers; call `done()` in a finally.
 * @param {{ dataRoot?: boolean, roles?: object, platform?: string, picker?: Function, portalPort?: number }} o
 */
export async function startAgent(o = {}) {
  const tmp = await mkdtemp(path.join(os.tmpdir(), 'rootline agent é & '))
  const configDir = path.join(tmp, 'cfg')
  const dataRoot = path.join(tmp, 'Test Data é')
  const install = path.join(tmp, 'Rootline')
  const tad = path.join(install, 'Test_Automation')
  await mkdir(configDir, { recursive: true })
  await mkdir(path.join(tad, 'Bluetooth'), { recursive: true })
  await mkdir(path.join(tad, 'DLB Tool (v2) & co'), { recursive: true })
  await writeFile(path.join(tad, 'tools.json'), JSON.stringify(MANIFEST))
  await writeFile(path.join(tad, 'Bluetooth', 'Bluetooth.bat'), '@echo off\r\n')
  await writeFile(path.join(tad, 'DLB Tool (v2) & co', 'DLB.bat'), '@echo off\r\n')
  await writeFile(path.join(install, 'evil.bat'), '@echo off\r\n')
  if (o.dataRoot !== false) await mkdir(dataRoot, { recursive: true })
  const cfg = { schemaVersion: 1, dataRoot: o.dataRoot === false ? null : dataRoot, minFreeSpaceMB: 0, ports: { dlb: 5011, ...(o.portalPort ? { portal: o.portalPort } : {}) } }
  await writeFile(path.join(configDir, 'config.json'), JSON.stringify(cfg, null, 2))
  if (o.roles) await writeFile(path.join(configDir, 'roles.json'), JSON.stringify(o.roles))
  const agentJson = { schemaVersion: 1, bind: '127.0.0.1', hostedOrigin: HOSTED, testAutomationDir: tad, tokens: [] }
  await writeFile(path.join(configDir, 'agent.json'), JSON.stringify(agentJson))
  const procs = fakeProcs()
  const codes = []
  const logs = []
  const opened = []
  const agent = createAgent({
    configDir, agentJson, localDir: path.join(tmp, 'local'), windowsUser: USER, version: '9.9.9-test',
    showCode: (c) => codes.push(c), log: (m) => logs.push(m),
    pickFolder: o.picker ?? (async () => null),
    openFolder: async (dir) => void opened.push(dir),
    toolsDeps: { spawn: procs.spawn, kill: procs.kill, shutdown: procs.shutdown, pidAlive: procs.pidAlive, sleep: procs.sleep, graceMs: procs.graceMs, platform: o.platform ?? 'win32' },
  })
  const port = await agent.listen(0, '127.0.0.1')

  /** Raw request (fetch can't set Host). */
  function req(method, p, { body, headers = {}, token, origin = LOCAL, host = `127.0.0.1:${port}`, raw } = {}) {
    const data = raw ?? (body === undefined ? (method === 'GET' ? undefined : '{}') : JSON.stringify(body))
    const h = { Host: host, ...(origin ? { Origin: origin } : {}), ...(token ? { 'X-Rootline-Token': token } : {}), ...headers }
    if (data !== undefined && !('Content-Type' in h)) h['Content-Type'] = 'application/json'
    return new Promise((resolve, reject) => {
      const r = http.request({ host: '127.0.0.1', port, method, path: p, headers: h, setHost: false }, (res) => {
        const chunks = []
        res.on('data', (c) => chunks.push(c))
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8')
          let json
          try {
            json = text ? JSON.parse(text) : undefined
          } catch {
            json = undefined
          }
          resolve({ status: res.statusCode, headers: res.headers, text, json })
        })
      })
      r.on('error', reject)
      if (data !== undefined) r.write(data)
      r.end()
    })
  }

  async function pair(origin = LOCAL) {
    const s = await req('POST', '/v1/pair/start', { origin })
    if (s.status !== 200) throw new Error(`pair/start ${s.status} ${s.text}`)
    const f = await req('POST', '/v1/pair/finish', { origin, body: { code: codes.at(-1) } })
    if (f.status !== 200) throw new Error(`pair/finish ${f.status} ${f.text}`)
    return f.json.token
  }

  async function auditLines() {
    const files = [path.join(dataRoot, 'audit.log'), path.join(tmp, 'local', 'audit.log')]
    const out = []
    for (const f of files) {
      const t = await readFile(f, 'utf8').catch(() => '')
      out.push(...t.split('\n').filter(Boolean).map((l) => JSON.parse(l)))
    }
    return out
  }

  async function done() {
    await agent.close()
    await rm(tmp, { recursive: true, force: true })
  }

  return { agent, port, req, pair, codes, logs, opened, procs, tmp, configDir, dataRoot, install, tad, auditLines, done }
}
