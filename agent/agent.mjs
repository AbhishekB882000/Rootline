#!/usr/bin/env node
// Rootline Agent: the one local API (decision D1), on http://127.0.0.1:47800.
// Launches, stops and reports on the test tools, picks the data folder, stores the portal's records
// ({dataRoot}\portal\db.json, D3) and lists recent sessions. The hosted and the local portal both use it.
// Design: Review/04_Local_Agent_Design.md. Node standard library only.
import { execFile, spawn } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createAudit } from './lib/audit.mjs'
import { createAuth } from './lib/auth.mjs'
import { DEFAULT_PORTS, agentPort, allowedOrigins, loadAgentJson, loadConfig, portalPort, saveAgentJson, saveConfig } from './lib/config.mjs'
import { checkDataRoot, DataRootUnavailable, notSetError, pickFolderWindows, unavailableError } from './lib/dataRoot.mjs'
import { createDb } from './lib/db.mjs'
import { BODY_LIMIT, DB_BODY_LIMIT, createHandler, readBody } from './lib/http.mjs'
import { latestSessions } from './lib/sessions.mjs'
import { createTools } from './lib/tools.mjs'
import { AgentError, agentLocalDir, configDir as defaultConfigDir, isInside, windowsUser as defaultUser } from './lib/util.mjs'
import { stat } from 'node:fs/promises'

export const API_VERSION = 1

const REPLY = Symbol('reply')
/** A response with its own status or headers; a handler's plain return value is the JSON body. */
const reply = (status, body, headers) => ({ [REPLY]: true, status, body, headers })
export const AGENT_DIR = path.dirname(fileURLToPath(import.meta.url))

export function agentVersion(dir = AGENT_DIR) {
  for (const p of [path.join(dir, 'VERSION'), path.join(dir, '..', 'VERSION')]) {
    try {
      return readFileSync(p, 'utf8').trim()
    } catch {
      /* next */
    }
  }
  return '0.0.0'
}

/** Explorer on this PC, showing the folder. */
function openFolderWindows(dir) {
  if (process.platform !== 'win32') return Promise.reject(new AgentError(501, 'not_windows', 'Opening folders only works on Windows.', ''))
  return new Promise((resolve, reject) => {
    const child = spawn('explorer.exe', [dir], { detached: true, stdio: 'ignore' })
    child.once('error', (err) => reject(new AgentError(500, 'open_failed', `Explorer could not open ${dir}: ${err.message}`, 'Open it from Explorer.')))
    child.once('spawn', () => {
      child.unref()
      resolve()
    })
  })
}

function printCode(code, expiresAt) {
  const t = expiresAt.toLocaleTimeString()
  console.log(`\n  ==============================================\n    Rootline pairing code:   ${code.slice(0, 3)} ${code.slice(3)}\n    Type it in the portal. Valid until ${t}.\n  ==============================================\n`)
}

/**
 * Builds the agent. Everything that touches this PC can be replaced (tests use temp folders and fakes).
 * @param {{
 *   configDir: string, agentJson: object, localDir?: string, windowsUser?: string, version?: string,
 *   pickFolder?: (title: string) => Promise<string|null>, showCode?: Function, toolsDeps?: object,
 *   openFolder?: (dir: string) => Promise<void>, portalPort?: number,
 *   log?: (msg: string) => void }} opts
 */
export function createAgent(opts) {
  const configDir = opts.configDir
  let agentJson = opts.agentJson
  const user = opts.windowsUser ?? defaultUser()
  const version = opts.version ?? agentVersion()
  const pickFolder = opts.pickFolder ?? pickFolderWindows
  const log = opts.log ?? console.error
  const openFolder = opts.openFolder ?? openFolderWindows
  let port = 0
  let picking = false
  // The local portal's port (config.json ports.portal): the agent allows http://localhost and
  // http://127.0.0.1 on it [AUDIT B1]. Kept up to date whenever config.json is read.
  let localPortalPort = opts.portalPort ?? DEFAULT_PORTS.portal

  const cfg = async () => {
    const c = await loadConfig(configDir)
    localPortalPort = portalPort(c)
    return c
  }
  const configRead = cfg().catch(() => {}) // an invalid config.json is reported by the routes that need it
  const installDir = () => path.dirname(path.resolve(agentJson.testAutomationDir))
  const dataRootValue = async () => (await cfg()).dataRoot ?? null

  const audit = createAudit({ dataRoot: dataRootValue, fallbackDir: opts.localDir ?? agentLocalDir(), windowsUser: user, log })
  const auth = createAuth({
    agentJson: () => agentJson,
    saveAgentJson: async (a) => {
      agentJson = a
      await saveAgentJson(configDir, a)
    },
    configDir, windowsUser: user, audit, showCode: opts.showCode ?? printCode,
  })

  /** The data root after the ensure_data_root checks (recreated if deleted). minFreeMB 0: records and reads are small. */
  async function ensureRoot(origin, minFreeMB = 0) {
    const root = await dataRootValue()
    if (!root) throw notSetError()
    try {
      const r = await checkDataRoot(root, { installDir: installDir(), minFreeMB, create: true })
      if (r.created) {
        log(`[agent] data folder ${r.path} was missing and has been created again`)
        await audit('data_root_recreated', { origin, result: 'ok', detail: r.path })
      }
      return r.path
    } catch (err) {
      if (err instanceof DataRootUnavailable) throw unavailableError(err)
      throw err
    }
  }

  async function dataRootStatus() {
    const c = await cfg()
    if (!c.dataRoot) return { path: null, set: false, ok: false, reason: 'not set' }
    try {
      await checkDataRoot(c.dataRoot, { installDir: installDir(), minFreeMB: c.minFreeSpaceMB, create: false })
      return { path: c.dataRoot, set: true, ok: true, reason: null }
    } catch (err) {
      if (err instanceof DataRootUnavailable) return { path: c.dataRoot, set: true, ok: false, reason: err.reason, fix: err.fix }
      throw err
    }
  }

  let healthCache = { at: 0, value: null }
  async function cachedDataRootStatus() {
    if (Date.now() - healthCache.at > 10_000) healthCache = { at: Date.now(), value: await dataRootStatus().catch(() => ({ set: false, ok: false })) }
    return healthCache.value
  }

  /** config.json problems, for the portal to show with the fix (B6-001). */
  async function configErrors() {
    try {
      await cfg()
      return []
    } catch (err) {
      if (err instanceof AgentError) return [{ message: err.message, fix: err.fix }]
      throw err
    }
  }

  const tools = createTools({
    testAutomationDir: () => agentJson.testAutomationDir,
    runDirs: async () => {
      const root = await dataRootValue().catch(() => null)
      return [...(root ? [path.join(root, 'run')] : []), path.join(configDir, 'run')]
    },
    ports: async () => ({ ...DEFAULT_PORTS, ...((await cfg()).ports ?? {}) }),
    audit,
    ...(opts.toolsDeps ?? {}),
  })

  const db = createDb({ root: () => ensureRoot(null) })

  async function json(req, limit = BODY_LIMIT) {
    const text = await readBody(req, limit)
    if (!text) return {}
    try {
      return JSON.parse(text)
    } catch {
      throw new AgentError(400, 'bad_json', 'The request body is not valid JSON.', 'Send a JSON object.')
    }
  }

  function requireToken(req) {
    const entry = auth.verify(req.headers['x-rootline-token'])
    if (!entry) throw new AgentError(401, 'not_paired', 'This browser is not paired with the Rootline agent on this PC.', 'Click "Connect this PC" in the portal and type the code shown in the agent window.')
    return entry
  }

  /** [method, pattern, handler, {token, role}] */
  const routes = [
    ['GET', /^\/v1\/health$/, async (req) => {
      const dr = await cachedDataRootStatus()
      return { agent: 'rootline', version, apiVersion: API_VERSION, paired: auth.verify(req.headers['x-rootline-token']) !== null, user, host: os.hostname(), dataRootSet: dr.set, dataRootOk: dr.ok, configErrors: await configErrors() }
    }, { token: false }],
    ['POST', /^\/v1\/pair\/start$/, async (req) => {
      await json(req)
      return auth.pairStart()
    }, { token: false }],
    ['POST', /^\/v1\/pair\/finish$/, async (req, { origin }) => {
      const { code } = await json(req)
      return auth.pairFinish(typeof code === 'string' ? code.replace(/\s+/g, '') : code, origin)
    }, { token: false }],
    ['POST', /^\/v1\/pair\/forget$/, async (req, { origin }) => {
      await json(req)
      await auth.forget(req.headers['x-rootline-token'], origin)
      return { forgotten: true }
    }, { role: null }],
    ['GET', /^\/v1\/whoami$/, async () => ({ windowsUser: user, displayName: os.userInfo().username, role: await auth.role() })],
    ['GET', /^\/v1\/tools$/, async () => ({ tools: await tools.list() })],
    ['POST', /^\/v1\/tools\/([^/]+)\/launch$/, async (req, { origin, m }) => {
      await json(req)
      return tools.launch(decodeURIComponent(m[1]), origin)
    }],
    ['POST', /^\/v1\/tools\/([^/]+)\/stop$/, async (req, { origin, m }) => {
      await json(req)
      return tools.stop(decodeURIComponent(m[1]), origin)
    }],
    ['GET', /^\/v1\/data-root$/, async () => {
      const s = await dataRootStatus()
      healthCache = { at: Date.now(), value: s }
      return s
    }],
    ['POST', /^\/v1\/data-root\/pick$/, async (req, { origin }) => {
      await json(req)
      if (picking) throw new AgentError(409, 'picker_open', 'The folder dialog is already open on this PC.', 'Finish or cancel it first (it may be behind other windows).')
      picking = true
      let chosen
      try {
        chosen = await pickFolder('Choose the Rootline data folder (all test data goes here)')
      } finally {
        picking = false
      }
      if (!chosen) return reply(204)
      const c = await cfg()
      let checked
      try {
        checked = await checkDataRoot(chosen, { installDir: installDir(), minFreeMB: c.minFreeSpaceMB, create: true })
      } catch (err) {
        if (err instanceof DataRootUnavailable) throw new AgentError(400, 'data_root_unusable', err.message, err.fix, { path: err.root, reason: err.reason })
        throw err
      }
      const old = c.dataRoot ?? null
      const fresh = await cfg() // re-read: a tool may have saved its settings meanwhile
      fresh.dataRoot = checked.path
      await saveConfig(configDir, fresh)
      healthCache = { at: 0, value: null }
      await audit('data_root_set', { origin, result: 'ok', detail: { old, new: checked.path } })
      return { path: checked.path, set: true, ok: true, reason: null }
    }, { role: 'admin' }],
    ['POST', /^\/v1\/data-root\/recheck$/, async (req, { origin }) => {
      await json(req)
      const c = await cfg()
      await ensureRoot(origin, c.minFreeSpaceMB)
      healthCache = { at: 0, value: null }
      return dataRootStatus()
    }],
    ['POST', /^\/v1\/sessions\/([^/]+)\/open$/, async (req, { origin, m }) => {
      await json(req)
      const root = await ensureRoot(origin)
      const id = decodeURIComponent(m[1])
      const s = (await latestSessions(root, 100000)).find((x) => x.id === id)
      if (!s) throw new AgentError(404, 'unknown_session', 'That session is not in sessions_index.json.', 'Refresh the list of sessions.')
      const dir = typeof s.dir === 'string' ? path.resolve(root, s.dir) : ''
      if (!dir || !isInside(dir, root)) throw new AgentError(403, 'outside_data_root', 'That session folder is not inside the data folder.', 'Open it from Explorer.')
      if (!(await stat(dir).then((x) => x.isDirectory(), () => false))) throw new AgentError(404, 'session_folder_missing', `The folder ${dir} no longer exists.`, 'It was moved or deleted.')
      await openFolder(dir)
      return { opened: true }
    }],
    ['GET', /^\/v1\/sessions$/, async (req, { url, origin }) => ({ sessions: await latestSessions(await ensureRoot(origin), url.searchParams.get('limit') ?? 2) })],
    ['GET', /^\/v1\/db$/, async () => {
      const { body, etag } = await db.get()
      return reply(200, body, { ETag: etag })
    }],
    ['PUT', /^\/v1\/db$/, async (req) => {
      const text = await readBody(req, DB_BODY_LIMIT)
      const { etag } = await db.put(text, req.headers['if-match'], { mayDeleteKnowledge: (await auth.role()) === 'admin' })
      return reply(200, { saved: true, etag }, { ETag: etag })
    }],
    ['POST', /^\/v1\/db\/restore$/, async (req, { origin }) => {
      const { from } = await json(req)
      const out = await db.restore(from)
      await audit('db_restore', { origin, result: 'ok', detail: from })
      return reply(200, out, { ETag: out.etag })
    }, { role: 'admin' }],
  ]

  async function route(req, ctx) {
    const known = routes.filter(([, re]) => re.test(ctx.url.pathname))
    if (!known.length) throw new AgentError(404, 'not_found', `${ctx.url.pathname} is not an agent endpoint.`, 'Check the agent API version (GET /v1/health).')
    const hit = known.find(([method]) => method === req.method)
    if (!hit) throw new AgentError(405, 'method_not_allowed', `${req.method} is not allowed on ${ctx.url.pathname}.`, `Use ${known.map(([m]) => m).join(' or ')}.`)
    const [method, re, fn, o = {}] = hit
    if (o.token !== false) {
      requireToken(req)
      const needed = o.role !== undefined ? o.role : method === 'GET' ? 'viewer' : 'tester'
      if (needed) await auth.requireRole(needed, ctx.origin)
    }
    const out = await fn(req, { ...ctx, m: ctx.url.pathname.match(re) })
    return out?.[REPLY] ? out : { body: out }
  }

  const handler = createHandler({
    port: () => port,
    origins: () => allowedOrigins(agentJson, localPortalPort),
    onRefusedOrigin: (origin) => void audit('refused_origin', { origin, result: 'denied' }),
    route,
    log,
  })
  const server = createServer(handler)
  server.requestTimeout = 6 * 60 * 1000 // the folder dialog may stay open for minutes
  server.headersTimeout = 10_000

  return {
    server,
    auth,
    tools,
    db,
    get port() {
      return port
    },
    /** Resolves the bound port. A busy port rejects with err.code EADDRINUSE: no other port is tried. */
    async listen(p, host = agentJson.bind) {
      await configRead // the portal port is known before the first request
      return new Promise((resolve, reject) => {
        const onError = (err) => reject(err)
        server.once('error', onError)
        server.listen({ port: p, host, exclusive: true }, () => { // reviewed-bind: agentJson.bind, refused unless loopback (agentJsonProblem)
          server.off('error', onError)
          port = server.address().port
          resolve(port)
        })
      })
    },
    close() {
      return new Promise((resolve) => {
        server.close(() => resolve())
        server.closeAllConnections?.()
      })
    },
  }
}

/**
 * `npm run dev` (server/toolLauncher.ts): run the agent inside the Vite process with the same code,
 * or reuse an agent that is already answering on the configured port (Rootline.bat starts one).
 */
/** True if a Rootline agent already answers on the port (this PC, any user's session on it). */
export async function agentRunning(p) {
  try {
    const r = await fetch(`http://127.0.0.1:${p}/v1/health`, { signal: AbortSignal.timeout(1000) })
    return (await r.json())?.agent === 'rootline'
  } catch {
    return false
  }
}

/** The local portal's port from config.json (ports.portal; 5173 when not set or unreadable). For vite.config.ts. */
export async function localPortalPort() {
  try {
    return portalPort(await loadConfig(defaultConfigDir()))
  } catch {
    return DEFAULT_PORTS.portal
  }
}

export async function startInProcess() {
  const configDir = defaultConfigDir()
  const cfg = await loadConfig(configDir)
  const p = agentPort(cfg)
  if (await agentRunning(p)) return { state: 'reused', port: p, close: async () => {} }
  const agentJson = await loadAgentJson(configDir, { agentDir: AGENT_DIR, askFolder: (t) => pickFolderWindows(t) })
  const agent = createAgent({ configDir, agentJson, portalPort: portalPort(cfg) })
  try {
    await agent.listen(p, agentJson.bind)
  } catch (err) {
    if (err.code === 'EADDRINUSE') throw new AgentError(1, 'port_busy', `Port ${p} is used by ${await portOwner(p)}. Close it, or set "ports.agent" in %APPDATA%\\Rootline\\config.json and VITE_LOCAL_AGENT_URL in the portal.`)
    throw err
  }
  return { state: 'started', port: p, close: () => agent.close() }
}

// ---------------------------------------------------------------- command line

const run = (file, args) => new Promise((resolve) => execFile(file, args, { windowsHide: true }, (err, stdout) => resolve(err ? '' : String(stdout))))

/** "<name> (pid n)" of whatever listens on the port, or "another program". */
export async function portOwner(p) {
  if (process.platform !== 'win32') return 'another program'
  const lines = (await run('netstat.exe', ['-ano', '-p', 'TCP'])).split(/\r?\n/)
  const line = lines.find((l) => /LISTENING/i.test(l) && new RegExp(`:${p}\\s`).test(l.trim().split(/\s+/)[1] + ' '))
  const pid = line?.trim().split(/\s+/).pop()
  if (!pid || !/^\d+$/.test(pid)) return 'another program'
  const csv = await run('tasklist.exe', ['/fi', `PID eq ${pid}`, '/fo', 'csv', '/nh'])
  const name = csv.match(/^"([^"]+)"/)?.[1]
  return `${name ?? 'a program'} (pid ${pid})`
}

async function autostart(install) {
  const appData = process.env.APPDATA
  if (process.platform !== 'win32' || !appData) throw new Error('Autostart is only available on Windows.')
  const lnk = path.join(appData, 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup', 'Rootline Agent.lnk')
  const bat = path.join(AGENT_DIR, 'Rootline-Agent.bat')
  const q = (s) => `'${s.replace(/'/g, "''")}'`
  const script = install
    ? `$s=(New-Object -ComObject WScript.Shell).CreateShortcut(${q(lnk)});$s.TargetPath=${q(bat)};$s.WorkingDirectory=${q(AGENT_DIR)};$s.WindowStyle=7;$s.Description='Rootline Agent';$s.Save()`
    : `if (Test-Path -LiteralPath ${q(lnk)}) { Remove-Item -LiteralPath ${q(lnk)} }`
  await new Promise((resolve, reject) => execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { windowsHide: true }, (err) => (err ? reject(err) : resolve())))
  console.log(install ? `Rootline Agent will start when you sign in (${lnk}).` : 'Rootline Agent no longer starts when you sign in.')
}

export async function main(argv = process.argv.slice(2)) {
  if (argv.includes('--install-autostart')) return autostart(true)
  if (argv.includes('--remove-autostart')) return autostart(false)
  const configDir = defaultConfigDir()
  const cfg = await loadConfig(configDir)
  const p = agentPort(cfg)
  const agentJson = await loadAgentJson(configDir, { agentDir: AGENT_DIR, askFolder: (t) => pickFolderWindows(t) })
  const agent = createAgent({ configDir, agentJson, portalPort: portalPort(cfg) })
  try {
    await agent.listen(p, agentJson.bind)
  } catch (err) {
    if (err.code === 'EADDRINUSE') {
      // Started again (the portal's Start agent link, autostart, a second double-click): the one that
      // is running already does the job, so leave quietly instead of stopping with an error.
      if (await agentRunning(p)) {
        console.log(`Rootline Agent is already running on port ${p}.`)
        return null
      }
      throw new AgentError(1, 'port_busy', `Port ${p} is used by ${await portOwner(p)}. Close it, or set "ports.agent" in %APPDATA%\\Rootline\\config.json and VITE_LOCAL_AGENT_URL in the portal.`)
    }
    throw err
  }
  console.log(`Rootline Agent ${agentVersion()} on http://${agentJson.bind}:${p} for ${defaultUser()}`)
  console.log(`  Tools:   ${agentJson.testAutomationDir}`)
  console.log(`  Portals: ${allowedOrigins(agentJson, portalPort(cfg)).join(', ')}`)
  if (!agentJson.hostedOrigin && !agentJson.allowedOrigins) console.log('  The hosted portal address is not set (agent.json hostedOrigin): only the local portal can connect.')
  console.log('Keep this window open while you use Rootline. Close it to stop the agent.')
  const stop = () => agent.close().then(() => process.exit(0))
  process.on('SIGINT', stop)
  process.on('SIGBREAK', stop)
  return agent
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().then((agent) => agent === null && process.exit(0)).catch((err) => {
    console.error(err instanceof AgentError ? `${err.message}${err.fix ? `\n${err.fix}` : ''}` : `Rootline Agent could not start: ${err?.stack ?? err}`)
    process.exit(1)
  })
}
