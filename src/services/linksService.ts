import { ENTITY_LABEL, entityPath } from '@/lib/entities'
import type { EntityRef } from '@/types'
import { db, findRecord, nowIso, recordActivity, respond } from './db'

export interface LinkedRecord {
  ref: EntityRef
  key: string
  title: string
  /** Raw status/result value for badge rendering, if the record has one. */
  status?: string
  typeLabel: string
  path: string
}

/** Synchronous lookup used by other services. Returns undefined for dangling refs. */
export function describe(ref: EntityRef): LinkedRecord | undefined {
  const base = { ref, typeLabel: ENTITY_LABEL[ref.type], path: entityPath(ref) }
  const pick = <T extends { id: string }>(items: T[]) => items.find((i) => i.id === ref.id)
  switch (ref.type) {
    case 'task': {
      const r = pick(db.tasks)
      return r && { ...base, key: r.key, title: r.title, status: r.status }
    }
    case 'issue': {
      const r = pick(db.issues)
      return r && { ...base, key: r.key, title: r.title, status: r.status }
    }
    case 'test_plan': {
      const r = pick(db.testPlans)
      return r && { ...base, key: r.key, title: r.name, status: r.status }
    }
    case 'test_suite': {
      const r = pick(db.testSuites)
      return r && { ...base, key: r.key, title: r.name }
    }
    case 'test_case': {
      const r = pick(db.testCases)
      return r && { ...base, key: r.key, title: r.title }
    }
    case 'test_execution': {
      const r = pick(db.testExecutions)
      const tc = r && db.testCases.find((c) => c.id === r.caseId)
      return r && { ...base, key: r.key, title: `${tc?.key ?? r.caseId} on FW ${r.firmwareVersion}`, status: r.result }
    }
    case 'field_case': {
      const r = pick(db.fieldCases)
      return r && { ...base, key: r.key, title: r.title, status: r.status }
    }
    case 'production_case': {
      const r = pick(db.productionCases)
      return r && { ...base, key: r.key, title: r.title, status: r.status }
    }
    case 'knowledge': {
      const r = pick(db.knowledge)
      return r && { ...base, key: r.key, title: r.title, status: r.type }
    }
    case 'tool': {
      const r = pick(db.tools)
      return r && { ...base, key: r.name, title: r.purpose }
    }
    case 'automation_script': {
      const r = pick(db.automationScripts)
      return r && { ...base, key: r.key, title: r.name, status: r.runs.at(-1)?.result }
    }
  }
}

const sameRef = (a: EntityRef, b: EntityRef) => a.type === b.type && a.id === b.id

export const linksService = {
  /** Resolves refs to display info, dropping any that no longer exist. */
  resolve(refs: EntityRef[]): Promise<LinkedRecord[]> {
    return respond(refs.map(describe).filter((r): r is LinkedRecord => Boolean(r)))
  },

  /** Connects two records in both directions and notes it on both timelines. */
  link(source: EntityRef, target: EntityRef): Promise<void> {
    const a = findRecord(source)
    const b = findRecord(target)
    if (!a || !b) return Promise.reject(new Error('Record not found.'))
    if (sameRef(source, target)) return Promise.reject(new Error('A record cannot link to itself.'))
    const now = nowIso()
    if (!a.links.some((l) => sameRef(l, target))) a.links.push(target)
    if (!b.links.some((l) => sameRef(l, source))) b.links.push(source)
    a.updatedAt = b.updatedAt = now
    const label = (ref: EntityRef) => describe(ref)?.key ?? ref.id
    recordActivity(source, { action: 'linked', summary: `Linked ${ENTITY_LABEL[target.type].toLowerCase()} ${label(target)}`, related: target })
    recordActivity(target, { action: 'linked', summary: `Linked ${ENTITY_LABEL[source.type].toLowerCase()} ${label(source)}`, related: source })
    return respond(undefined)
  },

  /** Removes a link in both directions. */
  unlink(source: EntityRef, target: EntityRef): Promise<void> {
    const a = findRecord(source)
    const b = findRecord(target)
    if (a) a.links = a.links.filter((l) => !sameRef(l, target))
    if (b) b.links = b.links.filter((l) => !sameRef(l, source))
    recordActivity(source, { action: 'updated', summary: `Unlinked ${describe(target)?.key ?? target.id}`, related: target })
    return respond(undefined)
  },
}
