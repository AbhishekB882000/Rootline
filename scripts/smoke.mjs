// End-to-end smoke test (P7 7.2, B8-002). Windows only; run after `npm run build`:
//   node scripts/smoke.mjs
// A real agent and serve.mjs run as child processes against a temporary config folder and data
// root (path with a space, "&" and "é"). The test pairs with a fixed code (NODE_ENV=test +
// ROOTLINE_AGENT_TEST_CODE), launches a dummy tool from a test tools.json (a .bat that starts and
// finishes one session through rootline_common), and finds that session in GET /v1/sessions.
// PYTHON = the Python with rootline_common's dependencies (default: python on PATH).
import { spawn } from 'node:child_process'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import http from 'node:http'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
let ORIGIN = '' // the local portal on its configured port (ports.portal), set below: the agent allows only that
const CODE = '246810'

if (process.platform !== 'win32') {
  console.log('smoke: skipped (the agent launches .bat tools: Windows only)')
  process.exit(0)
}

function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer()
    s.once('error', reject)
    s.listen(0, '127.0.0.1', () => {
      const { port } = s.address()
      s.close(() => resolve(port))
    })
  })
}

function request(port, method, p, { body, token, origin = ORIGIN } = {}) {
  const data = body === undefined ? (method === 'GET' ? undefined : '{}') : JSON.stringify(body)
  const headers = { Host: `127.0.0.1:${port}`, Origin: origin }
  if (token) headers['X-Rootline-Token'] = token
  if (data !== undefined) headers['Content-Type'] = 'application/json'
  return new Promise((resolve, reject) => {
    const r = http.request({ host: '127.0.0.1', port, method, path: p, headers, setHost: false, timeout: 10_000 }, (res) => {
      const chunks = []
      res.on('data', (c) => chunks.push(c))
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8')
        let json
        try {
          json = JSON.parse(text)
        } catch {
          json = undefined
        }
        resolve({ status: res.statusCode, text, json })
      })
    })
    r.on('error', reject)
    r.on('timeout', () => r.destroy(new Error(`${method} ${p}: timed out`)))
    if (data !== undefined) r.write(data)
    r.end()
  })
}

async function until(what, check, timeoutMs = 20_000) {
  const end = Date.now() + timeoutMs
  let last
  while (Date.now() < end) {
    try {
      last = await check()
      if (last) return last
    } catch (err) {
      last = err
    }
    await new Promise((r) => setTimeout(r, 250))
  }
  throw new Error(`smoke: ${what} did not happen in ${timeoutMs / 1000} s (last: ${last instanceof Error ? last.message : JSON.stringify(last)})`)
}

function start(name, script, env) {
  const child = spawn(process.execPath, [script], { cwd: root, env, stdio: ['ignore', 'pipe', 'pipe'] })
  const out = []
  child.stdout.on('data', (d) => out.push(String(d)))
  child.stderr.on('data', (d) => out.push(String(d)))
  child.output = () => `--- ${name} ---\n${out.join('')}`
  return child
}

function step(text) {
  console.log(`smoke: ${text}`)
}

const tmp = await mkdtemp(path.join(os.tmpdir(), 'rootline smoke é & '))
// The data root must be outside the program folder (the agent refuses it there).
const dataTmp = await mkdtemp(path.join(os.tmpdir(), 'rootline smoke data '))
const children = []
let ok = false
try {
  const configDir = path.join(tmp, 'config')
  const dataRoot = path.join(dataTmp, 'Test Data é')
  const tad = path.join(tmp, 'Test_Automation')
  const tool = path.join(tad, 'Smoke Tool')
  await Promise.all([configDir, dataRoot, tool].map((d) => mkdir(d, { recursive: true })))
  const agentPort = await freePort()
  const portalPort = await freePort()
  ORIGIN = `http://localhost:${portalPort}`
  await writeFile(path.join(configDir, 'config.json'), JSON.stringify({ schemaVersion: 1, dataRoot, minFreeSpaceMB: 0, ports: { agent: agentPort, portal: portalPort } }))
  await writeFile(path.join(configDir, 'agent.json'), JSON.stringify({ schemaVersion: 1, bind: '127.0.0.1', hostedOrigin: null, testAutomationDir: tad, tokens: [] }))
  await writeFile(path.join(tad, 'tools.json'), JSON.stringify({
    schemaVersion: 1,
    tools: [{ id: 'smoke', portalId: 'tool-smoke', code: 'SMOKE', name: 'Smoke tool', folder: 'Smoke Tool', launcher: 'Smoke.bat', kind: 'console', webPort: null, needsDataRootToStartSession: true, platforms: ['windows'], docs: 'Smoke Tool/README.md' }],
  }))
  // One session through rootline_common, started and finished, then the window closes.
  await writeFile(path.join(tool, 'Smoke.bat'), [
    '@echo off',
    '"%ROOTLINE_SMOKE_PYTHON%" -c "from rootline_common.session import Session; Session.start(\'SMOKE\', \'NA\').finish()" > "%~dp0smoke.log" 2>&1',
    '',
  ].join('\r\n'))
  const env = {
    ...process.env,
    ROOTLINE_CONFIG_DIR: configDir,
    NODE_ENV: 'test',
    ROOTLINE_AGENT_TEST_CODE: CODE,
    ROOTLINE_SMOKE_PYTHON: process.env.PYTHON || 'python',
    PYTHONPATH: path.join(root, 'Test_Automation', '_common'),
  }

  step('starting the agent and serve.mjs')
  const agent = start('agent', 'agent/agent.mjs', env)
  const portal = start('serve.mjs', 'server/serve.mjs', env)
  children.push(agent, portal)

  const health = await until('agent health', async () => {
    const r = await request(agentPort, 'GET', '/v1/health')
    return r.status === 200 && r.json?.agent === 'rootline' ? r.json : null
  })
  step(`agent ${health.version} is up; data root set: ${health.dataRootSet}, ok: ${health.dataRootOk}, config errors: ${health.configErrors?.length ?? 0}`)
  if (!health.dataRootOk || health.configErrors?.length) throw new Error(`smoke: unexpected health ${JSON.stringify(health)}`)
  // [AUDIT B1] The local portal is allowed on ports.portal only, not on 5173 or any other port.
  const elsewhere = `http://localhost:${portalPort === 5173 ? 5174 : 5173}`
  const refused = await request(agentPort, 'GET', '/v1/health', { origin: elsewhere })
  if (refused.status !== 403 || refused.json?.error !== 'origin_not_allowed') throw new Error(`smoke: ${elsewhere} was not refused (${refused.status})`)
  step(`the agent allows the local portal on port ${portalPort} only (${elsewhere}: 403)`)

  await until('the portal page', async () => {
    const r = await request(portalPort, 'GET', '/')
    return r.status === 200 && r.text.includes('<div id="root">')
  })
  step(`serve.mjs serves the portal on ${portalPort}`)

  const s = await request(agentPort, 'POST', '/v1/pair/start')
  if (s.status !== 200) throw new Error(`smoke: pair/start ${s.status} ${s.text}`)
  const f = await request(agentPort, 'POST', '/v1/pair/finish', { body: { code: CODE } })
  if (f.status !== 200 || !f.json?.token) throw new Error(`smoke: pair/finish ${f.status} ${f.text}`)
  const token = f.json.token
  step(`paired as ${f.json.user} (${f.json.role})`)

  const l = await request(agentPort, 'POST', '/v1/tools/smoke/launch', { token })
  if (l.status !== 200) throw new Error(`smoke: launch ${l.status} ${l.text}`)
  step('launched the dummy tool')

  const sessions = await until('the dummy tool session in /v1/sessions', async () => {
    const r = await request(agentPort, 'GET', '/v1/sessions?limit=2', { token })
    return r.status === 200 && r.json?.sessions?.some((x) => x.tool === 'SMOKE') ? r.json.sessions : null
  }, 60_000)
  const mine = sessions.find((x) => x.tool === 'SMOKE')
  step(`GET /v1/sessions?limit=2 lists it: ${mine.dir ?? mine.folder ?? JSON.stringify(mine)} (${mine.status})`)
  ok = true
} catch (err) {
  console.error(err instanceof Error ? err.message : err)
  for (const c of children) console.error(c.output())
} finally {
  for (const c of children) c.kill()
  await new Promise((r) => setTimeout(r, 500))
  for (const d of [tmp, dataTmp]) await rm(d, { recursive: true, force: true }).catch(() => undefined)
}
console.log(ok ? 'smoke: PASSED' : 'smoke: FAILED')
process.exit(ok ? 0 : 1)
