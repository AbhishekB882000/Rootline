import { describe, expect, it, vi } from 'vitest'
import { SessionHistory, type SessionMeta, type StorageLike } from './sessionHistory'
import source from './sessionHistory.ts?raw'

const KEY = 'rootline.sessions.v1'

function memoryStorage(init: Record<string, string> = {}): StorageLike & { data: Map<string, string> } {
  const data = new Map(Object.entries(init))
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, v) }
}

const s = (id: string, start: string): SessionMeta => ({ id, tool: 'SERIAL', device: 'COM3', start, status: 'completed', dir: `D:\\Data\\SERIAL\\${id}` })

function storageEvent(key: string): Event {
  return Object.assign(new Event('storage'), { key })
}

describe('sessionHistory', () => {
  it('push 3: 2 remain, newest first, the oldest is dropped', () => {
    const store = memoryStorage()
    const h = new SessionHistory(store, null, KEY)
    h.push(s('a', '2026-12-14T08:00:00.000+05:30'))
    h.push(s('b', '2026-12-14T09:00:00.000+05:30'))
    h.push(s('c', '2026-12-14T10:00:00.000+05:30'))
    expect(h.items().map((x) => x.id)).toEqual(['c', 'b'])
    expect(JSON.parse(store.data.get(KEY)!)).toEqual({ schema: 1, items: h.items() })
  })

  it('a corrupt or old value resets to empty', () => {
    for (const bad of ['{not json', JSON.stringify({ schema: 0, items: [] }), JSON.stringify({ schema: 1, items: [{ id: 1 }] }), '[]']) {
      const h = new SessionHistory(memoryStorage({ [KEY]: bad }), null, KEY)
      expect(h.items()).toEqual([])
    }
  })

  it('a storage event from another tab updates this instance', () => {
    const shared = memoryStorage()
    const events = new EventTarget()
    const tabA = new SessionHistory(shared, events, KEY)
    const tabB = new SessionHistory(shared, events, KEY)
    const seen = vi.fn()
    tabB.subscribe(seen)
    tabA.push(s('x', '2026-12-14T10:00:00.000+05:30'))
    events.dispatchEvent(storageEvent(KEY)) // the browser fires this in the other tabs
    expect(tabB.items().map((x) => x.id)).toEqual(['x'])
    expect(seen).toHaveBeenCalledTimes(1)
    events.dispatchEvent(storageEvent('some.other.key'))
    expect(seen).toHaveBeenCalledTimes(1)
  })

  it('replace takes the agent list; no file APIs are used', () => {
    const h = new SessionHistory(memoryStorage(), null, KEY)
    h.replace([s('1', '2026-12-13T10:00:00.000+05:30'), s('2', '2026-12-14T10:00:00.000+05:30'), s('3', '2026-12-12T10:00:00.000+05:30')])
    expect(h.items().map((x) => x.id)).toEqual(['2', '1'])
    expect(source).not.toMatch(/node:fs|unlink|rmdir|removeItem|showDirectoryPicker|FileSystem/)
  })
})
