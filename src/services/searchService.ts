import type { EntityRef } from '@/types'
import { db, matchesText, respond } from './db'
import { describe, type LinkedRecord } from './linksService'

const MAX_RESULTS = 12

/** Global search across all record types, for the command palette. */
export const searchService = {
  search(query: string): Promise<LinkedRecord[]> {
    const q = query.trim()
    if (q.length < 2) return respond([])
    const refs: EntityRef[] = [
      ...db.issues.filter((i) => matchesText(q, i.key, i.title, i.chargerModel, ...i.tags)).map((i) => ({ type: 'issue' as const, id: i.id })),
      ...db.tasks.filter((t) => matchesText(q, t.key, t.title)).map((t) => ({ type: 'task' as const, id: t.id })),
      ...db.knowledge.filter((k) => matchesText(q, k.key, k.title, ...k.tags)).map((k) => ({ type: 'knowledge' as const, id: k.id })),
      ...db.testCases.filter((c) => matchesText(q, c.key, c.title)).map((c) => ({ type: 'test_case' as const, id: c.id })),
      ...db.fieldCases.filter((c) => matchesText(q, c.key, c.title, c.site, c.chargerSerial)).map((c) => ({ type: 'field_case' as const, id: c.id })),
      ...db.productionCases.filter((c) => matchesText(q, c.key, c.title, c.batch)).map((c) => ({ type: 'production_case' as const, id: c.id })),
      ...db.tools.filter((t) => matchesText(q, t.name, t.purpose)).map((t) => ({ type: 'tool' as const, id: t.id })),
      ...db.testPlans.filter((p) => matchesText(q, p.key, p.name, p.release)).map((p) => ({ type: 'test_plan' as const, id: p.id })),
      ...db.automationScripts.filter((s) => matchesText(q, s.key, s.name)).map((s) => ({ type: 'automation_script' as const, id: s.id })),
    ]
    return respond(
      refs
        .slice(0, MAX_RESULTS)
        .map(describe)
        .filter((r): r is LinkedRecord => Boolean(r)),
    )
  },
}
