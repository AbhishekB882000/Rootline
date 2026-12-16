// Portal records on disk (D3, A5-001, A5-003): {dataRoot}\portal\db.json, read and written only
// here. Optimistic concurrency with ETag / If-Match, atomic writes, 3 rolling .bak files and
// 14 daily backups.
import { createHash } from 'node:crypto'
import { copyFile, mkdir, readdir, readFile, stat, unlink } from 'node:fs/promises'
import path from 'node:path'
import { AgentError, localDate, renameRetry, writeAtomic } from './util.mjs'

export const KEEP_DAILY = 14
const BAKS = ['bak1', 'bak2', 'bak3']
const DAILY_RE = /^backup-\d{4}-\d{2}-\d{2}\.json$/

export const etagOf = (buf) => `"${createHash('sha256').update(buf).digest('hex')}"`

/** The knowledge entries of a records document ({ knowledge: [{ id, key }, ...] }). */
const knowledgeEntries = (doc) => (Array.isArray(doc?.knowledge) ? doc.knowledge.filter((k) => k && typeof k.id === 'string') : [])
const knowledgeIds = (doc) => knowledgeEntries(doc).map((k) => k.id)

/** @param {{ root: () => Promise<string>, now?: () => Date }} opts  root() throws when no data root */
export function createDb({ root, now = () => new Date() }) {
  let queue = Promise.resolve()
  /** One write at a time (this process is the only writer). */
  const serial = (fn) => {
    const run = queue.then(fn, fn)
    queue = run.catch(() => {})
    return run
  }

  async function files() {
    const dir = path.join(await root(), 'portal')
    return { dir, db: path.join(dir, 'db.json') }
  }

  async function backups(dir) {
    const names = await readdir(dir).catch(() => [])
    const daily = names.filter((n) => DAILY_RE.test(n)).sort().reverse().map((n) => n.replace(/\.json$/, ''))
    const baks = BAKS.filter((b) => names.includes(`db.json.${b}`))
    return [...baks, ...daily]
  }

  async function readCurrent() {
    const { dir, db } = await files()
    const buf = await readFile(db).catch((err) => {
      if (err.code === 'ENOENT') return null
      throw err
    })
    return { dir, db, buf }
  }

  function parse(buf) {
    try {
      const v = JSON.parse(buf.toString('utf8'))
      return typeof v === 'object' && v !== null && !Array.isArray(v) ? v : undefined
    } catch {
      return undefined
    }
  }

  async function get() {
    const { dir, buf } = await readCurrent()
    if (!buf) throw new AgentError(404, 'no_db', 'There are no portal records on this PC yet.', 'Records are created when you save the first one.')
    if (parse(buf) === undefined) {
      throw new AgentError(409, 'db_corrupt', 'The portal records file (portal\\db.json) is damaged.', 'Restore it from a backup (an admin can do it in the portal).', { backups: await backups(dir) })
    }
    return { body: buf, etag: etagOf(buf) }
  }

  async function writeNew(dir, db, text) {
    await mkdir(dir, { recursive: true })
    const tmp = `${db}.tmp`
    await writeAtomic(tmp, text) // write + fsync (then renamed into place below)
    if (await exists(db)) {
      for (let i = BAKS.length - 1; i > 0; i--) {
        const from = `${db}.${BAKS[i - 1]}`
        if (await exists(from)) await renameRetry(from, `${db}.${BAKS[i]}`)
      }
      await renameRetry(db, `${db}.${BAKS[0]}`)
    }
    await renameRetry(tmp, db)
    await daily(dir, db)
  }

  async function daily(dir, db) {
    const today = path.join(dir, `backup-${localDate(now())}.json`)
    if (!(await exists(today))) await copyFile(db, today)
    const old = (await readdir(dir)).filter((n) => DAILY_RE.test(n)).sort().reverse().slice(KEEP_DAILY)
    for (const n of old) await unlink(path.join(dir, n)).catch(() => {})
  }

  /**
   * If-Match: the current ETag, or * when there is no db.json yet. `mayDeleteKnowledge`: only an
   * admin's save may leave out knowledge entries that are on disk.
   */
  function put(text, ifMatch, { mayDeleteKnowledge = false } = {}) {
    return serial(async () => {
      if (!ifMatch) throw new AgentError(428, 'if_match_required', 'Saving records needs the If-Match header.', 'Send the ETag of the records you loaded (or * for the first save).')
      let parsed
      try {
        parsed = JSON.parse(text)
      } catch {
        throw new AgentError(400, 'bad_json', 'The records are not valid JSON.', 'This is a bug in the portal; report it.')
      }
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) throw new AgentError(400, 'bad_json', 'The records must be a JSON object.', 'This is a bug in the portal; report it.')
      const { dir, db, buf } = await readCurrent()
      const current = buf ? etagOf(buf) : null
      const matches = current === null ? ifMatch === '*' : ifMatch === current
      if (!matches) {
        throw new AgentError(412, 'db_conflict', current ? 'The records were changed by another window or the other portal since you loaded them.' : 'There are no records on disk yet.',
          'Reload to get the latest records, then make your change again.', { etag: current })
      }
      if (!mayDeleteKnowledge && buf) {
        const kept = new Set(knowledgeIds(parsed))
        const gone = knowledgeEntries(parse(buf)).filter((k) => !kept.has(k.id)).map((k) => k.key ?? k.id)
        if (gone.length) {
          throw new AgentError(403, 'admin_required', `Only an admin can delete knowledge entries (${gone.join(', ')}).`,
            'Reload to get them back. Ask a Rootline admin on this PC (roles.json) to delete an entry.', { missing: gone })
        }
      }
      await writeNew(dir, db, text)
      return { etag: etagOf(Buffer.from(text, 'utf8')) }
    })
  }

  /** Restore from bak1..3 or backup-YYYY-MM-DD; the file being replaced is kept as db.json.corrupt-<ts> if damaged. */
  function restore(from) {
    return serial(async () => {
      let src
      const { dir, db, buf } = await readCurrent()
      if (typeof from === 'string' && /^bak[123]$/.test(from)) src = `${db}.${from}`
      else if (typeof from === 'string' && /^backup-\d{4}-\d{2}-\d{2}$/.test(from)) src = path.join(dir, `${from}.json`)
      else throw new AgentError(400, 'bad_backup_name', `"${String(from).slice(0, 40)}" is not a backup name.`, 'Use bak1, bak2, bak3 or backup-YYYY-MM-DD.')
      const data = await readFile(src).catch(() => null)
      if (!data) throw new AgentError(404, 'no_backup', `Backup ${from} does not exist.`, 'Pick one of the listed backups.', { backups: await backups(dir) })
      if (parse(data) === undefined) throw new AgentError(409, 'backup_corrupt', `Backup ${from} is damaged too.`, 'Pick an older backup.', { backups: await backups(dir) })
      if (buf && parse(buf) === undefined) {
        await renameRetry(db, `${db}.corrupt-${now().toISOString().replace(/[:.]/g, '-')}`)
      }
      await writeNew(dir, db, data.toString('utf8'))
      return { etag: etagOf(data), from }
    })
  }

  return { get, put, restore }
}

async function exists(p) {
  return stat(p).then(() => true, () => false)
}
