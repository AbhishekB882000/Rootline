import { db, isStore, replaceStore, respond, saveUser, STORE_KEYS } from './db'

export interface DataStats {
  records: number
  /** Approximate size of the saved data, in KB. */
  sizeKb: number
}

/** Backup, restore and erase for the browser-stored data (until a real backend exists). */
export const dataService = {
  stats(): Promise<DataStats> {
    const records = STORE_KEYS.filter((k) => k !== 'activity').reduce((n, k) => n + db[k].length, 0)
    return respond({ records, sizeKb: Math.ceil(JSON.stringify(db).length / 1024) })
  },

  /** Everything as one JSON document, for a backup file. */
  exportJson(): Promise<string> {
    return respond(JSON.stringify({ app: 'rootline', version: 1, exportedAt: new Date().toISOString(), data: db }, null, 2))
  },

  /** Replaces all data with a previously exported file. */
  importJson(text: string): Promise<DataStats> {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      return Promise.reject(new Error('Not a valid JSON file.'))
    }
    const data = parsed && typeof parsed === 'object' && 'data' in parsed ? (parsed as { data: unknown }).data : parsed
    if (!isStore(data)) return Promise.reject(new Error('This file is not a Rootline export.'))
    replaceStore(data)
    return dataService.stats()
  },

  /** A preference, not a record: no activity event. The caller reloads the page to apply it. */
  setUserName(name: string): Promise<void> {
    saveUser(name)
    return respond(undefined)
  },

  /** Deletes all records and activity. */
  eraseAll(): Promise<void> {
    replaceStore({})
    return respond(undefined)
  },
}
