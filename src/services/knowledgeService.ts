import type { KnowledgeEntry, KnowledgeType } from '@/types'
import { addBacklinks, CURRENT_USER, db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, recordCollections, respond, type Page, type PageQuery } from './db'
import { ASK_ADMIN, role } from './storeSync'

export interface KnowledgeQuery extends PageQuery {
  type?: KnowledgeType
  product?: string
  search?: string
}

export type NewKnowledgeEntry = Omit<KnowledgeEntry, 'id' | 'key' | 'createdAt' | 'updatedAt' | 'author'>

export type KnowledgePatch = Partial<Pick<KnowledgeEntry, 'type' | 'title' | 'summary' | 'body' | 'products' | 'firmwareVersions' | 'tags'>>

/** Who added an entry and who changed it last, from its activity (the history). */
export interface KnowledgeHistory {
  addedBy: string
  addedAt: string
  /** The last edit, if any. */
  editedBy?: string
  editedAt?: string
  edits: number
}

const FIELD_LABEL: Record<keyof KnowledgePatch, string> = {
  type: 'type',
  title: 'title',
  summary: 'summary',
  body: 'details',
  products: 'products',
  firmwareVersions: 'firmware',
  tags: 'tags',
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** Only a records admin deletes knowledge: everyone else adds and edits, and the history stays. */
export function canDeleteKnowledge(): boolean {
  return role() === 'admin'
}

function filterKnowledge(query: Omit<KnowledgeQuery, 'offset' | 'limit'>): KnowledgeEntry[] {
  return db.knowledge
    .filter((k) => !query.type || k.type === query.type)
    .filter((k) => !query.product || k.products.includes(query.product))
    .filter((k) => matchesText(query.search, k.key, k.title, k.summary, k.body, ...k.tags, ...k.firmwareVersions))
    .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
}

export const knowledgeService = {
  list(query: KnowledgeQuery = {}): Promise<Page<KnowledgeEntry>> {
    return respond(paginate(filterKnowledge(query), query))
  },

  /** Counts per type for the same search/product, for the type tabs. */
  countByType(query: Omit<KnowledgeQuery, 'type' | 'offset' | 'limit'> = {}): Promise<Record<KnowledgeType | 'all', number>> {
    const items = filterKnowledge(query)
    const counts = { all: items.length, rca: 0, known_issue: 0, troubleshooting: 0, firmware_behavior: 0, procedure: 0, tool_guide: 0, lesson: 0 }
    for (const k of items) counts[k.type] += 1
    return respond(counts)
  },

  listProducts(): Promise<string[]> {
    return respond([...new Set(db.knowledge.flatMap((k) => k.products))].sort())
  },

  get(id: string): Promise<KnowledgeEntry> {
    return respond(findOrThrow(db.knowledge, id, 'Knowledge entry'))
  },

  /** Typically called from the "issue closed → save to knowledge base" prompt. */
  create(input: NewKnowledgeEntry): Promise<KnowledgeEntry> {
    const now = nowIso()
    const entry: KnowledgeEntry = { ...input, id: nextId('kb'), key: nextKey(db.knowledge.map((k) => k.key), 'KB', 3), author: CURRENT_USER, createdAt: now, updatedAt: now }
    db.knowledge.push(entry)
    addBacklinks({ type: 'knowledge', id: entry.id }, entry.links)
    const related = entry.links.find((l) => l.type === 'issue')
    recordActivity({ type: 'knowledge', id: entry.id }, { action: 'created', summary: `Saved ${entry.key}: ${entry.title}`, related })
    return respond(entry)
  },

  /** Saves only what changed; the history says which fields (and the old and new title). */
  update(id: string, patch: KnowledgePatch): Promise<KnowledgeEntry> {
    const entry = findOrThrow(db.knowledge, id, 'Knowledge entry')
    const changed = (Object.keys(patch) as (keyof KnowledgePatch)[]).filter((k) => patch[k] !== undefined && !same(patch[k], entry[k]))
    if (changed.length === 0) return respond(entry)
    const oldTitle = entry.title
    for (const k of changed) Object.assign(entry, { [k]: patch[k] })
    entry.updatedAt = nowIso()
    const fields = changed.map((k) => (k === 'title' ? `title (was “${oldTitle}”)` : FIELD_LABEL[k]))
    recordActivity({ type: 'knowledge', id }, { action: 'updated', summary: `Edited ${fields.join(', ')}` })
    return respond(entry)
  },

  /** Who added each entry and who edited it last (by id), from the activity log. */
  history(ids: string[]): Promise<Record<string, KnowledgeHistory>> {
    const out: Record<string, KnowledgeHistory> = {}
    const wanted = new Set(ids)
    for (const k of db.knowledge) if (wanted.has(k.id)) out[k.id] = { addedBy: k.author, addedAt: k.createdAt, edits: 0 }
    for (const a of db.activity) {
      const h = a.entity.type === 'knowledge' ? out[a.entity.id] : undefined
      if (!h) continue
      if (a.action === 'created') {
        h.addedBy = a.actor
        h.addedAt = a.at
      } else if (a.action === 'updated') {
        h.edits += 1
        if (!h.editedAt || a.at >= h.editedAt) {
          h.editedBy = a.actor
          h.editedAt = a.at
        }
      }
    }
    return respond(out)
  },

  /**
   * Admin only. Records linked to the entry keep everything but the link; its history stays in
   * the activity log. The shared records and the agent refuse a save without it from anyone else.
   */
  remove(id: string): Promise<void> {
    if (!canDeleteKnowledge()) throw new Error(`Only an admin can delete knowledge entries. ${ASK_ADMIN}`)
    const entry = findOrThrow(db.knowledge, id, 'Knowledge entry')
    db.knowledge = db.knowledge.filter((k) => k.id !== id)
    const now = nowIso()
    for (const [type, records] of recordCollections()) {
      for (const record of records) {
        if (!record.links.some((l) => l.type === 'knowledge' && l.id === id)) continue
        record.links = record.links.filter((l) => !(l.type === 'knowledge' && l.id === id))
        record.updatedAt = now
        recordActivity({ type, id: record.id }, { action: 'updated', summary: `Linked knowledge entry ${entry.key} deleted` })
      }
    }
    recordActivity({ type: 'knowledge', id }, { action: 'deleted', summary: `Deleted ${entry.key}: ${entry.title}` })
    return respond(undefined)
  },
}
