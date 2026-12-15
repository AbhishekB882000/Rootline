/** Test helpers: an in-memory Durable Object storage (same calls the Worker uses). */

export class MemoryStorage {
  readonly data = new Map<string, unknown>()
  async get<T>(key: string | string[]): Promise<T | undefined | Map<string, T>> {
    if (Array.isArray(key)) {
      const out = new Map<string, T>()
      for (const k of key) if (this.data.has(k)) out.set(k, structuredClone(this.data.get(k)) as T)
      return out
    }
    return structuredClone(this.data.get(key)) as T | undefined
  }
  async put(entries: Record<string, unknown>): Promise<void> {
    for (const [k, v] of Object.entries(entries)) this.data.set(k, structuredClone(v))
  }
  async delete(keys: string[]): Promise<number> {
    let n = 0
    for (const k of keys) if (this.data.delete(k)) n++
    return n
  }
  /** All or nothing: a failure inside restores the data as it was. */
  async transaction<T>(fn: (txn: MemoryStorage) => Promise<T>): Promise<T> {
    const before = new Map(this.data)
    try {
      return await fn(this)
    } catch (err) {
      this.data.clear()
      for (const [k, v] of before) this.data.set(k, v)
      throw err
    }
  }
}
