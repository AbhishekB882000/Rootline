/**
 * The last two test sessions (metadata only) [A5-002]. Filled from the agent's
 * {dataRoot}\sessions_index.json, kept in localStorage so the card shows at once on the next visit,
 * and shared between tabs through the `storage` event. It never deletes or touches files.
 */
import { STORAGE_KEYS } from '@/config'

export const MAX_SESSIONS = 2

export interface SessionMeta {
  id: string
  tool: string
  device: string
  start: string
  status: string
  dir: string
}

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

interface Stored {
  schema: 1
  items: SessionMeta[]
}

const isMeta = (v: unknown): v is SessionMeta => {
  if (!v || typeof v !== 'object') return false
  const o = v as Record<string, unknown>
  return ['id', 'tool', 'device', 'start', 'status', 'dir'].every((k) => typeof o[k] === 'string')
}

const time = (s: SessionMeta) => {
  const t = Date.parse(s.start)
  return Number.isNaN(t) ? -Infinity : t
}

/** Newest first, one entry per id, at most MAX_SESSIONS. */
function normalise(items: SessionMeta[]): SessionMeta[] {
  const byId = new Map<string, SessionMeta>()
  for (const s of items) byId.set(s.id, s)
  return [...byId.values()].sort((a, b) => time(b) - time(a)).slice(0, MAX_SESSIONS)
}

export class SessionHistory {
  private list: SessionMeta[]
  private readonly listeners = new Set<() => void>()
  private readonly storage: StorageLike | null
  private readonly key: string

  constructor(storage: StorageLike | null, events: EventTarget | null, key: string = STORAGE_KEYS.sessions) {
    this.storage = storage
    this.key = key
    this.list = this.read()
    events?.addEventListener('storage', (e) => {
      if ((e as Event & { key?: string | null }).key !== this.key) return
      this.list = this.read()
      this.emit()
    })
  }

  /** A bad or old value resets to empty (and is overwritten on the next save). */
  private read(): SessionMeta[] {
    try {
      const raw = this.storage?.getItem(this.key)
      if (!raw) return []
      const v = JSON.parse(raw) as Partial<Stored>
      if (v?.schema !== 1 || !Array.isArray(v.items) || !v.items.every(isMeta)) return []
      return normalise(v.items)
    } catch {
      return []
    }
  }

  private save(): void {
    try {
      this.storage?.setItem(this.key, JSON.stringify({ schema: 1, items: this.list } satisfies Stored))
    } catch {
      /* storage blocked or full: the card still works for this page */
    }
  }

  private emit(): void {
    for (const l of this.listeners) l()
  }

  items(): SessionMeta[] {
    return this.list
  }

  /** Add sessions (newest wins); only the newest MAX_SESSIONS are kept. */
  push(...entries: SessionMeta[]): void {
    this.set(normalise([...this.list, ...entries.filter(isMeta)]))
  }

  /** The agent's newest sessions replace what is shown. */
  replace(entries: SessionMeta[]): void {
    this.set(normalise(entries.filter(isMeta)))
  }

  private set(next: SessionMeta[]): void {
    if (JSON.stringify(next) === JSON.stringify(this.list)) return
    this.list = next
    this.save()
    this.emit()
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }
}

function browserStorage(): StorageLike | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

/** The portal's instance. */
export const sessionHistory = new SessionHistory(browserStorage(), typeof window === 'undefined' ? null : window)
