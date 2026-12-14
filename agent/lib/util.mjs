// Small helpers shared by the agent modules: errors, times, folders, atomic JSON.
import { randomBytes } from 'node:crypto'
import { open, rename, mkdir, readFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'

/** An error the agent answers with: {error, message, fix} and an HTTP status. */
export class AgentError extends Error {
  /**
   * @param {number} status
   * @param {string} code
   * @param {string} message
   * @param {string} [fix]
   * @param {Record<string, unknown>} [extra]
   */
  constructor(status, code, message, fix = '', extra = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fix = fix
    this.extra = extra
  }

  body() {
    return { error: this.code, message: this.message, fix: this.fix, ...this.extra }
  }
}

const pad = (n, w = 2) => String(n).padStart(w, '0')

/** ISO 8601 with milliseconds and the local offset, e.g. 2026-12-14T09:30:05.123+05:30 (same as timeutil.iso). */
export function isoNow(d = new Date()) {
  const off = -d.getTimezoneOffset()
  const sign = off >= 0 ? '+' : '-'
  const a = Math.abs(off)
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}` +
    `${sign}${pad(Math.floor(a / 60))}:${pad(a % 60)}`
  )
}

/** Local calendar date, YYYY-MM-DD. */
export function localDate(d = new Date()) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** 'DOMAIN\user' on Windows (what roles.json lists, same as rootline_common.platform.windows_user). */
export function windowsUser(env = process.env) {
  const user = env.USERNAME || os.userInfo().username
  return process.platform === 'win32' && env.USERDOMAIN ? `${env.USERDOMAIN}\\${user}` : user
}

/** The test-only override every Rootline part honours (rootline_common.paths.CONFIG_DIR_ENV). */
export const CONFIG_DIR_ENV = 'ROOTLINE_CONFIG_DIR'

/** %APPDATA%\Rootline: config.json, agent.json, roles.json, run\. */
export function configDir(env = process.env) {
  if (env[CONFIG_DIR_ENV]) return env[CONFIG_DIR_ENV]
  return path.join(env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming'), 'Rootline')
}

/** %LOCALAPPDATA%\Rootline\agent: the agent's audit log when no data root is set. */
export function agentLocalDir(env = process.env) {
  if (env[CONFIG_DIR_ENV]) return path.join(env[CONFIG_DIR_ENV], 'logs', 'agent')
  return path.join(env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'Rootline', 'agent')
}

/** Read a JSON file; undefined when it doesn't exist. A parse error throws (with .parseError = true). */
export async function readJson(file) {
  let text
  try {
    text = await readFile(file, 'utf8')
  } catch (err) {
    if (err.code === 'ENOENT') return undefined
    throw err
  }
  try {
    return JSON.parse(text.replace(/^\uFEFF/, ''))
  } catch (err) {
    err.parseError = true
    throw err
  }
}

/** Write text to file.tmp, fsync, then rename over file (Windows: retried while a reader holds it). */
export async function writeAtomic(file, text) {
  await mkdir(path.dirname(file), { recursive: true })
  const tmp = `${file}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`
  const fh = await open(tmp, 'wx')
  try {
    await fh.writeFile(text, 'utf8')
    await fh.sync()
  } finally {
    await fh.close()
  }
  await renameRetry(tmp, file)
}

/** fs.rename, retried for up to 1 s on EPERM/EBUSY/EACCES (antivirus or a reader holding the file). */
export async function renameRetry(from, to) {
  for (let i = 0; ; i++) {
    try {
      await rename(from, to)
      return
    } catch (err) {
      if (i >= 49 || !['EPERM', 'EBUSY', 'EACCES'].includes(err.code)) throw err
      await new Promise((r) => setTimeout(r, 20))
    }
  }
}

/** True if `child` is `parent` or inside it (case-insensitive on Windows). */
export function isInside(child, parent) {
  const norm = (p) => (process.platform === 'win32' ? path.resolve(p).toLowerCase() : path.resolve(p))
  const rel = path.relative(norm(parent), norm(child))
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel))
}

/** True if a process with this pid exists (a pid we may not signal still counts as alive). */
export function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try {
    process.kill(pid, 0)
    return true
  } catch (err) {
    return err.code === 'EPERM'
  }
}
