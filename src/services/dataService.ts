import { assertWritable, db, displayName, isStore, loadInto, persist, replaceStore, respond, saveUser, STORE_KEYS, type Store } from './db'
import { mergeStores, role } from './storeSync'

export interface DataStats {
  records: number
  /** Approximate size of the records, in KB. */
  sizeKb: number
}

export type ImportMode = 'merge' | 'replace'

/** Only an admin on this PC may replace or erase all records (checked by the agent's roles.json). */
function requireAdmin(what: string): void {
  if (role() !== 'admin') throw new Error(`${what} needs the admin role on this PC. Ask a Rootline admin (listed in roles.json).`)
}

/** Backup, import and erase. The records themselves live on this PC's disk, through the agent. */
export const dataService = {
  stats(): Promise<DataStats> {
    const records = STORE_KEYS.filter((k) => k !== 'activity').reduce((n, k) => n + db[k].length, 0)
    return respond({ records, sizeKb: Math.ceil(JSON.stringify(db).length / 1024) })
  },

  /** Everything as one JSON document, for a backup file. Works in read-only mode too. */
  exportJson(): Promise<string> {
    return respond(JSON.stringify({ app: 'rootline', version: 1, exportedAt: new Date().toISOString(), data: db }, null, 2))
  },

  /**
   * Adds a previously exported file. `merge` (the default) keeps every record that is here and adds
   * or updates the file's records (the newer one wins). `replace` (admin only) swaps everything.
   */
  importJson(text: string, mode: ImportMode = 'merge'): Promise<DataStats> {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      return Promise.reject(new Error('Not a valid JSON file.'))
    }
    const data = parsed && typeof parsed === 'object' && 'data' in parsed ? (parsed as { data: unknown }).data : parsed
    if (!isStore(data)) return Promise.reject(new Error('This file is not a Rootline export.'))
    try {
      if (mode === 'replace') {
        requireAdmin('Replacing all records')
        replaceStore(data)
      } else {
        assertWritable()
        loadInto(mergeStores(db as Store, data).merged)
        persist()
      }
    } catch (err) {
      return Promise.reject(err)
    }
    return dataService.stats()
  },

  displayName(): string {
    return displayName()
  },

  /** A preference, not a record: no activity event. Records always name the Windows user. */
  setUserName(name: string): Promise<void> {
    saveUser(name)
    return respond(undefined)
  },

  /** Deletes all records and activity (admin only). */
  eraseAll(): Promise<void> {
    try {
      requireAdmin('Erasing all records')
      replaceStore({})
    } catch (err) {
      return Promise.reject(err)
    }
    return respond(undefined)
  },
}
