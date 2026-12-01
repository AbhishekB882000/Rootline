import type { KnowledgeEntry, KnowledgeType } from '@/types'
import { addBacklinks, CURRENT_USER, db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, respond, type Page, type PageQuery } from './db'

export interface KnowledgeQuery extends PageQuery {
  type?: KnowledgeType
  product?: string
  search?: string
}

export type NewKnowledgeEntry = Omit<KnowledgeEntry, 'id' | 'key' | 'createdAt' | 'updatedAt' | 'author'>

export type KnowledgePatch = Partial<Pick<KnowledgeEntry, 'type' | 'title' | 'summary' | 'body' | 'products' | 'firmwareVersions' | 'tags'>>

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

  update(id: string, patch: KnowledgePatch): Promise<KnowledgeEntry> {
    const entry = findOrThrow(db.knowledge, id, 'Knowledge entry')
    Object.assign(entry, patch, { updatedAt: nowIso() })
    recordActivity({ type: 'knowledge', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ')}` })
    return respond(entry)
  },
}
