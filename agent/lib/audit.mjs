// audit.log: one JSON line per security-relevant event (P3 §3.5), shared with the Python tools.
// {dataRoot}\audit.log when the data root is set and reachable, else %LOCALAPPDATA%\Rootline\agent\audit.log.
import { appendFile, mkdir, stat } from 'node:fs/promises'
import path from 'node:path'
import { isoNow } from './util.mjs'

export const ACTIONS = new Set([
  'pair', 'pair_fail', 'unpair', 'launch', 'stop', 'data_root_set', 'data_root_recreated', 'db_restore',
  'refused_origin', 'role_denied',
])

/**
 * @param {{ dataRoot: () => Promise<string|null>, fallbackDir: string, windowsUser: string, log?: (msg: string) => void }} opts
 */
export function createAudit({ dataRoot, fallbackDir, windowsUser, log = console.error }) {
  async function file() {
    const root = await dataRoot().catch(() => null)
    if (root && (await stat(root).then((s) => s.isDirectory(), () => false))) return path.join(root, 'audit.log')
    await mkdir(fallbackDir, { recursive: true })
    return path.join(fallbackDir, 'audit.log')
  }

  /** Never throws: a failed audit write is reported on the console, not to the caller. */
  return async function audit(action, { origin = null, ...detail } = {}) {
    if (!ACTIONS.has(action)) log(`[audit] unknown action ${action}`)
    const entry = { ts: isoNow(), windowsUser, origin, action, ...detail }
    try {
      const f = await file()
      await appendFile(f, `${JSON.stringify(entry)}\n`, 'utf8')
      return f
    } catch (err) {
      log(`[audit] could not write ${action}: ${err.message}`)
      return null
    }
  }
}
