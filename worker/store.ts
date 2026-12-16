/**
 * The shared portal records, kept in one Durable Object (see index.ts). The same contract as the
 * agent's {dataRoot}\portal\db.json (agent/lib/db.mjs): one JSON document, optimistic concurrency
 * with ETag / If-Match, the last 3 saves (bak1..bak3) and one backup a day for 14 days.
 *
 * Plain logic over a small key-value interface, so it runs in Node tests with a Map. The document
 * is stored in chunks: a Durable Object value is size-limited, the records are not.
 *
 * Keys:
 *   meta            { cur, seq, baks, daily }
 *   roles           { admins, viewers }
 *   v:<ver>:n       number of chunks of version <ver>
 *   v:<ver>:<i>     chunk i (a string)
 */

export interface KV {
  get<T>(key: string): Promise<T | undefined>
  getMany<T>(keys: string[]): Promise<Map<string, T>>
  put(entries: Record<string, unknown>): Promise<void>
  delete(keys: string[]): Promise<void>
  /** Runs fn atomically (a Durable Object storage transaction). */
  transaction<T>(fn: () => Promise<T>): Promise<T>
}

export type Role = 'viewer' | 'tester' | 'admin'

export class StoreError extends Error {
  readonly status: number
  readonly code: string
  readonly fix: string
  readonly extra: Record<string, unknown>
  constructor(status: number, code: string, message: string, fix: string, extra: Record<string, unknown> = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fix = fix
    this.extra = extra
  }
}

interface Meta {
  /** The version being served; null = no records yet. */
  cur: number | null
  /** The last version number handed out. */
  seq: number
  /** Earlier versions, newest first: bak1, bak2, bak3. */
  baks: number[]
  /** First save of each day (UTC date → version), the newest 14 days. */
  daily: Record<string, number>
}

export interface Roles {
  admins: string[]
  viewers: string[]
}

/** Characters per chunk: at most ~120 KB even if every character needs 3 bytes. */
export const CHUNK_CHARS = 40_000
export const MAX_DOC_CHARS = 25 * 1024 * 1024
export const KEEP_DAILY = 14
const KEEP_BAKS = 3
const EMPTY_META: Meta = { cur: null, seq: 0, baks: [], daily: {} }

export const etagOf = (ver: number) => `"r${ver}"`

/**
 * The keys (KB-001, ...) of the knowledge entries in a records document. Found by pattern, not by
 * parsing: parsing megabytes of JSON would cost the Worker's CPU budget. A knowledge entry's key
 * is the only `"key":"KB-…"` in the document (text inside a value has its quotes escaped). This
 * stops deletes made in the portal by someone who isn't an admin; the backups cover the rest.
 */
export function knowledgeKeys(text: string): Set<string> {
  return new Set(Array.from(text.matchAll(/(?<!\\)"key":"(KB-\d+)"/g), (m) => m[1]))
}

export interface PutOptions {
  /** May this save remove knowledge entries? Only an admin's. */
  mayDeleteKnowledge?: boolean
}
const norm = (email: string) => email.trim().toLowerCase()
const EMAIL_RE = /^[^\s@]+@[^\s@]+$/

export function createStore(kv: KV, today: () => string = () => new Date().toISOString().slice(0, 10)) {
  const meta = async (): Promise<Meta> => ({ ...EMPTY_META, ...((await kv.get<Meta>('meta')) ?? {}) })

  async function readVersion(ver: number): Promise<string | null> {
    const n = await kv.get<number>(`v:${ver}:n`)
    if (typeof n !== 'number') return null
    const keys = Array.from({ length: n }, (_, i) => `v:${ver}:${i}`)
    const parts: string[] = []
    // getMany takes at most 128 keys at a time
    for (let i = 0; i < keys.length; i += 128) {
      const got = await kv.getMany<string>(keys.slice(i, i + 128))
      for (const k of keys.slice(i, i + 128)) {
        const part = got.get(k)
        if (typeof part !== 'string') return null
        parts.push(part)
      }
    }
    return parts.join('')
  }

  async function writeVersion(ver: number, text: string): Promise<void> {
    const n = Math.max(1, Math.ceil(text.length / CHUNK_CHARS))
    const entries: Record<string, unknown> = { [`v:${ver}:n`]: n }
    for (let i = 0; i < n; i++) entries[`v:${ver}:${i}`] = text.slice(i * CHUNK_CHARS, (i + 1) * CHUNK_CHARS)
    const keys = Object.keys(entries)
    for (let i = 0; i < keys.length; i += 128) {
      await kv.put(Object.fromEntries(keys.slice(i, i + 128).map((k) => [k, entries[k]])))
    }
  }

  async function dropVersion(ver: number): Promise<void> {
    const n = (await kv.get<number>(`v:${ver}:n`)) ?? 0
    const keys = [`v:${ver}:n`, ...Array.from({ length: n }, (_, i) => `v:${ver}:${i}`)]
    for (let i = 0; i < keys.length; i += 128) await kv.delete(keys.slice(i, i + 128))
  }

  /** Makes text the current version and keeps bak1..3 and the daily backups; drops the rest. */
  async function commit(m: Meta, text: string): Promise<number> {
    const ver = m.seq + 1
    await writeVersion(ver, text)
    const before = new Set([m.cur, ...m.baks, ...Object.values(m.daily)].filter((v): v is number => typeof v === 'number'))
    const baks = m.cur === null ? m.baks : [m.cur, ...m.baks].slice(0, KEEP_BAKS)
    const daily = { ...m.daily }
    if (!(today() in daily)) daily[today()] = ver
    const days = Object.keys(daily).sort().reverse()
    for (const d of days.slice(KEEP_DAILY)) delete daily[d]
    const next: Meta = { cur: ver, seq: ver, baks, daily }
    await kv.put({ meta: next })
    const keep = new Set([ver, ...baks, ...Object.values(daily)])
    for (const v of before) if (!keep.has(v)) await dropVersion(v)
    return ver
  }

  function backupNames(m: Meta): string[] {
    const baks = m.baks.map((_, i) => `bak${i + 1}`)
    const daily = Object.keys(m.daily).sort().reverse().map((d) => `backup-${d}`)
    return [...baks, ...daily]
  }

  return {
    /** The records and their ETag; no_db when nothing was saved yet. */
    async get(): Promise<{ text: string; etag: string }> {
      const m = await meta()
      if (m.cur === null) throw new StoreError(404, 'no_db', 'There are no shared records yet.', 'Records are created when you save the first one.')
      const text = await readVersion(m.cur)
      if (text === null) {
        throw new StoreError(409, 'db_corrupt', 'The shared records are damaged (a part is missing).', 'An admin can restore them from a backup.', { backups: backupNames(m) })
      }
      return { text, etag: etagOf(m.cur) }
    },

    /** If-Match: the current ETag, or * when there are no records yet. Returns the new ETag. */
    put(text: string, ifMatch: string | null, opts: PutOptions = {}): Promise<string> {
      return kv.transaction(async () => {
        if (!ifMatch) throw new StoreError(428, 'if_match_required', 'Saving records needs the If-Match header.', 'Send the ETag of the records you loaded (or * for the first save).')
        if (text.length > MAX_DOC_CHARS) throw new StoreError(413, 'too_large', 'The records are larger than 25 MB.', 'Export a backup and remove old records, or ask for a larger limit.')
        // A cheap shape check: parsing megabytes of JSON here would cost the Worker's CPU budget.
        // The portal always sends JSON.stringify of an object.
        const t = text.trim()
        if (!t.startsWith('{') || !t.endsWith('}')) throw new StoreError(400, 'bad_json', 'The records must be a JSON object.', 'This is a bug in the portal; report it.')
        const m = await meta()
        const current = m.cur === null ? null : etagOf(m.cur)
        const matches = current === null ? ifMatch === '*' : ifMatch === current
        if (!matches) {
          throw new StoreError(412, 'db_conflict', current ? 'The records were changed by someone else since you loaded them.' : 'There are no shared records yet.',
            'Reload to get the latest records, then make your change again.', { etag: current })
        }
        if (!opts.mayDeleteKnowledge && m.cur !== null) {
          const before = await readVersion(m.cur)
          const kept = knowledgeKeys(text)
          const gone = before === null ? [] : [...knowledgeKeys(before)].filter((k) => !kept.has(k))
          if (gone.length) {
            throw new StoreError(403, 'admin_required', `Only an admin can delete knowledge entries (${gone.join(', ')}).`,
              'Reload to get them back. Ask a Rootline admin to delete an entry.', { missing: gone })
          }
        }
        return etagOf(await commit(m, text))
      })
    },

    async backups(): Promise<string[]> {
      return backupNames(await meta())
    },

    /** Restores bak1..3 or backup-YYYY-MM-DD as a new version (the current one becomes bak1). */
    restore(from: unknown): Promise<string> {
      return kv.transaction(async () => {
        const m = await meta()
        let ver: number | undefined
        if (typeof from === 'string' && /^bak[123]$/.test(from)) ver = m.baks[Number(from.slice(3)) - 1]
        else if (typeof from === 'string' && /^backup-\d{4}-\d{2}-\d{2}$/.test(from)) ver = m.daily[from.slice(7)]
        else throw new StoreError(400, 'bad_backup_name', `"${String(from).slice(0, 40)}" is not a backup name.`, 'Use bak1, bak2, bak3 or backup-YYYY-MM-DD.')
        const text = ver === undefined ? null : await readVersion(ver)
        if (text === null) throw new StoreError(404, 'no_backup', `Backup ${from} does not exist.`, 'Pick one of the listed backups.', { backups: backupNames(m) })
        return etagOf(await commit(m, text))
      })
    },

    /** The role of a signed-in user. The first person ever to sign in becomes admin. Not listed = tester. */
    role(user: string): Promise<Role> {
      return kv.transaction(async () => {
        const u = norm(user)
        let roles = await kv.get<Roles>('roles')
        if (!roles) {
          roles = { admins: [u], viewers: [] }
          await kv.put({ roles })
        }
        if (roles.admins.includes(u)) return 'admin'
        if (roles.viewers.includes(u)) return 'viewer'
        return 'tester'
      })
    },

    async roles(): Promise<Roles> {
      return (await kv.get<Roles>('roles')) ?? { admins: [], viewers: [] }
    },

    /** Replaces the admin and viewer lists. There must stay at least one admin, and it must be valid emails. */
    setRoles(input: unknown, by: string): Promise<Roles> {
      return kv.transaction(async () => {
        const r = input as Partial<Roles> | null
        const list = (v: unknown, name: string): string[] => {
          if (!Array.isArray(v)) throw new StoreError(400, 'bad_roles', `${name} must be a list of emails.`, 'Send { "admins": [...], "viewers": [...] }.')
          const out = [...new Set(v.map((x) => (typeof x === 'string' ? norm(x) : '')).filter(Boolean))]
          const bad = out.find((x) => !EMAIL_RE.test(x))
          if (bad) throw new StoreError(400, 'bad_roles', `"${bad.slice(0, 60)}" is not an email address.`, 'Use the email people sign in with.')
          return out
        }
        const admins = list(r?.admins, 'admins')
        const viewers = list(r?.viewers, 'viewers').filter((v) => !admins.includes(v))
        if (!admins.length) throw new StoreError(400, 'no_admin', 'There must be at least one admin.', 'Keep yourself or someone else as admin.')
        if (!admins.includes(norm(by))) {
          // Allowed, but only on purpose: an admin removing themselves can't undo it.
          if ((r as { removeSelf?: unknown })?.removeSelf !== true) {
            throw new StoreError(400, 'removing_self', 'You are removing your own admin role.', 'Send removeSelf: true if you mean it; another admin can add you back.')
          }
        }
        const roles = { admins, viewers }
        await kv.put({ roles })
        return roles
      })
    },
  }
}

export type Store = ReturnType<typeof createStore>
