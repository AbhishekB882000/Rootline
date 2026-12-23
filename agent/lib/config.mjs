// %APPDATA%\Rootline\config.json (shared/config.schema.json, also read by every Python tool)
// and %APPDATA%\Rootline\agent.json (the agent's own settings and paired browsers).
import { copyFile, stat } from 'node:fs/promises'
import net from 'node:net'
import path from 'node:path'
import { AgentError, readJson, writeAtomic } from './util.mjs'

// ocppWs and evacCsmsHttp are accepted but not used: the OCPP test CSMS listens for chargers on 9091
// (its own Settings), and EVAC takes its mock CSMS ports from the test profile.
export const DEFAULT_PORTS = Object.freeze({
  agent: 47800, portal: 5173, dlb: 5000, ocpp: 5100, ocppWs: 9000, rms: 5200, evac: 5300, evacCsmsHttp: 9080,
})
export const DEFAULT_MIN_FREE_MB = 1024
const KNOWN_KEYS = new Set(['schemaVersion', 'dataRoot', 'ports', 'certsDir', 'minFreeSpaceMB', 'tools', 'network'])

export function defaultConfig() {
  return {
    schemaVersion: 1, dataRoot: null, ports: {}, certsDir: null, minFreeSpaceMB: DEFAULT_MIN_FREE_MB, tools: {},
    network: { csmsBind: 'adapter', csmsAdapterIp: null, allowAllInterfaces: false },
  }
}

const isObj = (v) => typeof v === 'object' && v !== null && !Array.isArray(v)
const isPort = (v) => Number.isInteger(v) && v >= 1 && v <= 65535

/**
 * The checks of shared/config.schema.json, written out (the agent has no dependencies).
 * Returns the first problem as "field: what is wrong", or null. Unknown top-level keys are allowed.
 */
export function configProblem(cfg) {
  if (!isObj(cfg)) return '(file): it is not a JSON object'
  if (cfg.schemaVersion !== 1) return 'schemaVersion: must be 1'
  if ('dataRoot' in cfg && cfg.dataRoot !== null && (typeof cfg.dataRoot !== 'string' || !cfg.dataRoot)) return 'dataRoot: must be a folder path or null'
  if ('certsDir' in cfg && cfg.certsDir !== null && (typeof cfg.certsDir !== 'string' || !cfg.certsDir)) return 'certsDir: must be a folder path or null'
  if ('ports' in cfg) {
    if (!isObj(cfg.ports)) return 'ports: must be an object'
    for (const [k, v] of Object.entries(cfg.ports)) {
      if (!(k in DEFAULT_PORTS)) return `ports.${k}: unknown port name`
      if (!isPort(v)) return `ports.${k}: must be a whole number from 1 to 65535`
    }
  }
  if ('minFreeSpaceMB' in cfg && !(Number.isInteger(cfg.minFreeSpaceMB) && cfg.minFreeSpaceMB >= 0)) return 'minFreeSpaceMB: must be a whole number, 0 or more'
  if ('tools' in cfg) {
    if (!isObj(cfg.tools)) return 'tools: must be an object'
    for (const [k, v] of Object.entries(cfg.tools)) if (!isObj(v)) return `tools.${k}: must be an object`
  }
  if ('network' in cfg) {
    const n = cfg.network
    if (!isObj(n)) return 'network: must be an object'
    for (const k of Object.keys(n)) if (!['csmsBind', 'csmsAdapterIp', 'allowAllInterfaces'].includes(k)) return `network.${k}: unknown setting`
    if ('csmsBind' in n && !['adapter', 'loopback', 'all'].includes(n.csmsBind)) return 'network.csmsBind: must be adapter, loopback or all'
    if ('csmsAdapterIp' in n && n.csmsAdapterIp !== null && typeof n.csmsAdapterIp !== 'string') return 'network.csmsAdapterIp: must be text or null'
    if ('allowAllInterfaces' in n && typeof n.allowAllInterfaces !== 'boolean') return 'network.allowAllInterfaces: must be true or false'
  }
  return null
}

export function unknownConfigKeys(cfg) {
  return Object.keys(cfg).filter((k) => !KNOWN_KEYS.has(k))
}

/** config.json merged over the defaults (as rootline_common.config.load). Missing file = defaults. */
export async function loadConfig(dir) {
  const file = path.join(dir, 'config.json')
  let data
  try {
    data = await readJson(file)
  } catch (err) {
    throw new AgentError(500, 'config_invalid', `${file} is not valid JSON (${err.message})`, `Fix it, or restore config.json.bak next to it.`)
  }
  const cfg = defaultConfig()
  if (data === undefined) return cfg
  const problem = configProblem(data)
  if (problem) throw new AgentError(500, 'config_invalid', `${file}: ${problem}`, 'Fix that setting, or restore config.json.bak next to it.')
  for (const [k, v] of Object.entries(data)) cfg[k] = isObj(v) && isObj(cfg[k]) ? { ...cfg[k], ...v } : v
  return cfg
}

/** Atomic save that keeps one config.json.bak (as rootline_common.config.save). */
export async function saveConfig(dir, cfg) {
  const problem = configProblem(cfg)
  if (problem) throw new AgentError(500, 'config_invalid', `Refused to save config.json: ${problem}`, 'This is a bug in the agent; report it.')
  const file = path.join(dir, 'config.json')
  const exists = await stat(file).then(() => true, () => false)
  if (exists) await copyFile(file, `${file}.bak`)
  await writeAtomic(file, JSON.stringify(cfg, null, 2))
}

export function agentPort(cfg) {
  return cfg.ports?.agent ?? DEFAULT_PORTS.agent
}

// ---------------------------------------------------------------- agent.json

/** The local portal's port: config.json ports.portal, else 5173. */
export function portalPort(cfg) {
  return cfg?.ports?.portal ?? DEFAULT_PORTS.portal
}

/** The local portal: http://localhost and http://127.0.0.1 on that one port, nothing else [AUDIT B1]. */
export function localOrigins(port = DEFAULT_PORTS.portal) {
  if (!isPort(port)) throw new Error(`not a port: ${port}`)
  return [`http://localhost:${port}`, `http://127.0.0.1:${port}`]
}

/** The local origins on the default port (5173). */
export const LOCAL_ORIGINS = Object.freeze(localOrigins())

/** A loopback address: 127.0.0.0/8 or ::1. Nothing else may be bound (04 §2). */
export function isLoopback(host) {
  if (host === '::1') return true
  return net.isIPv4(host) && host.split('.')[0] === '127'
}

/** "https://host[:port]" with nothing after it, or http on localhost / 127.0.0.1. */
export function isOrigin(value) {
  if (typeof value !== 'string') return false
  let u
  try {
    u = new URL(value)
  } catch {
    return false
  }
  if (u.origin !== value) return false
  if (u.protocol === 'https:') return true
  return u.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(u.hostname)
}

export function agentJsonProblem(a) {
  if (!isObj(a)) return '(file): it is not a JSON object'
  if (typeof a.bind !== 'string' || !isLoopback(a.bind)) return `bind: "${a.bind}" is not a loopback address. The agent only listens on 127.0.0.1`
  if (a.hostedOrigin !== null && !isOrigin(a.hostedOrigin)) return 'hostedOrigin: must be an https origin such as https://rootline.example.com, or null'
  if (a.allowedOrigins !== undefined && a.allowedOrigins !== null) {
    if (!Array.isArray(a.allowedOrigins) || !a.allowedOrigins.every(isOrigin)) return 'allowedOrigins: must be a list of origins (https://..., or http://localhost:<port>)'
  }
  if (typeof a.testAutomationDir !== 'string' || !path.isAbsolute(a.testAutomationDir)) return 'testAutomationDir: must be the full path of the Test_Automation folder'
  if (!Array.isArray(a.tokens)) return 'tokens: must be a list'
  return null
}

/**
 * The origins the agent answers: allowedOrigins if set, else the hosted origin plus the local portal
 * on `port` (config.json ports.portal).
 */
export function allowedOrigins(a, port = DEFAULT_PORTS.portal) {
  if (Array.isArray(a.allowedOrigins)) return [...a.allowedOrigins]
  return [...(a.hostedOrigin ? [a.hostedOrigin] : []), ...localOrigins(port)]
}

/**
 * agent.json, created on first run (P3 §3.6): hostedOrigin from agent/defaults.json, bind 127.0.0.1,
 * testAutomationDir = ..\Test_Automation if it has tools.json, else asked with `askFolder`.
 */
export async function loadAgentJson(dir, { agentDir, askFolder } = {}) {
  const file = path.join(dir, 'agent.json')
  let a
  try {
    a = await readJson(file)
  } catch (err) {
    throw new AgentError(500, 'agent_json_invalid', `${file} is not valid JSON (${err.message})`, 'Fix it, or delete it: the agent creates a new one (paired browsers must pair again).')
  }
  if (a === undefined) {
    const defaults = (await readJson(path.join(agentDir, 'defaults.json'))) ?? {}
    let tad = path.resolve(agentDir, '..', 'Test_Automation')
    if (!(await hasManifest(tad))) {
      const picked = askFolder ? await askFolder('Select the Test_Automation folder (it contains tools.json)') : null
      if (!picked || !(await hasManifest(picked))) {
        throw new AgentError(500, 'no_test_automation', 'The Test_Automation folder (with tools.json) was not found next to the agent.',
          'Start the agent from the Rootline folder, or choose the Test_Automation folder when asked.')
      }
      tad = path.resolve(picked)
    }
    a = { schemaVersion: 1, bind: '127.0.0.1', hostedOrigin: defaults.hostedOrigin ?? null, testAutomationDir: tad, tokens: [] }
    await saveAgentJson(dir, a)
  }
  const problem = agentJsonProblem(a)
  if (problem) throw new AgentError(500, 'agent_json_invalid', `${file}: ${problem}`, 'Fix that setting in agent.json.')
  return a
}

export async function saveAgentJson(dir, a) {
  await writeAtomic(path.join(dir, 'agent.json'), JSON.stringify(a, null, 2))
}

async function hasManifest(dir) {
  return stat(path.join(dir, 'tools.json')).then((s) => s.isFile(), () => false)
}
