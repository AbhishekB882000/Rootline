import type { FieldCase, FieldCaseStatus, ProductionCase, ProductionCaseStatus, Severity } from '@/types'
import { CURRENT_USER, db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, respond, type Page, type PageQuery } from './db'

const severityRank: Record<Severity, number> = { critical: 0, major: 1, minor: 2 }

export interface FieldQuery extends PageQuery {
  status?: FieldCaseStatus[]
  severity?: Severity[]
  search?: string
  /** Hide resolved cases. */
  openOnly?: boolean
}

export type NewFieldCase = Omit<FieldCase, 'id' | 'key' | 'status' | 'investigationSteps' | 'pendingActions' | 'createdAt' | 'updatedAt' | 'links'>

export type NewProductionCase = Omit<ProductionCase, 'id' | 'key' | 'status' | 'recurrence' | 'createdAt' | 'updatedAt' | 'links'>

export type FieldCasePatch = Partial<Pick<FieldCase, 'suspectedCause' | 'resolution'>>

export const FIELD_STATUSES: FieldCaseStatus[] = ['open', 'investigating', 'awaiting_site_visit', 'monitoring', 'resolved']

export const fieldService = {
  list(query: FieldQuery = {}): Promise<Page<FieldCase>> {
    const items = db.fieldCases
      .filter((c) => !query.openOnly || c.status !== 'resolved')
      .filter((c) => !query.status?.length || query.status.includes(c.status))
      .filter((c) => !query.severity?.length || query.severity.includes(c.severity))
      .filter((c) => matchesText(query.search, c.key, c.title, c.site, c.location, c.customer, c.chargerSerial, c.chargerModel, c.firmwareVersion))
      .sort((a, b) => severityRank[a.severity] - severityRank[b.severity] || b.updatedAt.localeCompare(a.updatedAt))
    return respond(paginate(items, query))
  },

  get(id: string): Promise<FieldCase> {
    return respond(findOrThrow(db.fieldCases, id, 'Field case'))
  },

  create(input: NewFieldCase): Promise<FieldCase> {
    const now = nowIso()
    const c: FieldCase = {
      ...input,
      id: nextId('fc'),
      key: nextKey(db.fieldCases.map((x) => x.key), 'FLD', 3),
      status: 'open',
      investigationSteps: [],
      pendingActions: [],
      createdAt: now,
      updatedAt: now,
      links: [],
    }
    db.fieldCases.push(c)
    recordActivity({ type: 'field_case', id: c.id }, { action: 'created', summary: `Created ${c.key}: ${c.title} (${c.site})` })
    return respond(c)
  },

  setStatus(id: string, to: FieldCaseStatus, note?: string): Promise<FieldCase> {
    const c = findOrThrow(db.fieldCases, id, 'Field case')
    const from = c.status
    c.status = to
    c.updatedAt = nowIso()
    recordActivity({ type: 'field_case', id }, { action: 'status_changed', from, to, summary: note?.trim() || `Status ${from} → ${to}` })
    return respond(c)
  },

  update(id: string, patch: FieldCasePatch): Promise<FieldCase> {
    const c = findOrThrow(db.fieldCases, id, 'Field case')
    Object.assign(c, patch, { updatedAt: nowIso() })
    recordActivity({ type: 'field_case', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ').replace('suspectedCause', 'suspected cause')}` })
    return respond(c)
  },

  addInvestigationStep(id: string, text: string): Promise<FieldCase> {
    const c = findOrThrow(db.fieldCases, id, 'Field case')
    const at = nowIso()
    c.investigationSteps.push({ id: nextId('step'), at, text: text.trim(), by: CURRENT_USER })
    c.updatedAt = at
    recordActivity({ type: 'field_case', id }, { action: 'commented', summary: `Investigation: ${text.trim()}` })
    return respond(c)
  },

  addPendingAction(id: string, text: string, owner: string): Promise<FieldCase> {
    const c = findOrThrow(db.fieldCases, id, 'Field case')
    c.pendingActions.push({ id: nextId('pa'), text: text.trim(), owner: owner.trim() || CURRENT_USER, done: false })
    c.updatedAt = nowIso()
    recordActivity({ type: 'field_case', id }, { action: 'updated', summary: `Added action: ${text.trim()}` })
    return respond(c)
  },

  togglePendingAction(id: string, actionId: string): Promise<FieldCase> {
    const c = findOrThrow(db.fieldCases, id, 'Field case')
    const a = findOrThrow(c.pendingActions, actionId, 'Action')
    a.done = !a.done
    c.updatedAt = nowIso()
    recordActivity({ type: 'field_case', id }, { action: 'updated', summary: `${a.done ? 'Completed' : 'Reopened'} action: ${a.text}` })
    return respond(c)
  },
}

export interface ProductionQuery extends PageQuery {
  status?: ProductionCaseStatus[]
  severity?: Severity[]
  search?: string
  openOnly?: boolean
}

export type ProductionCasePatch = Partial<Pick<ProductionCase, 'containment' | 'correctiveAction'>>

export const PRODUCTION_STATUSES: ProductionCaseStatus[] = ['open', 'containment', 'corrective_action', 'monitoring', 'closed']

export const productionService = {
  list(query: ProductionQuery = {}): Promise<Page<ProductionCase>> {
    const items = db.productionCases
      .filter((c) => !query.openOnly || c.status !== 'closed')
      .filter((c) => !query.status?.length || query.status.includes(c.status))
      .filter((c) => !query.severity?.length || query.severity.includes(c.severity))
      .filter((c) => matchesText(query.search, c.key, c.title, c.line, c.station, c.batch, c.chargerModel, c.firmwareVersion))
      .sort((a, b) => severityRank[a.severity] - severityRank[b.severity] || b.updatedAt.localeCompare(a.updatedAt))
    return respond(paginate(items, query))
  },

  get(id: string): Promise<ProductionCase> {
    return respond(findOrThrow(db.productionCases, id, 'Production case'))
  },

  create(input: NewProductionCase): Promise<ProductionCase> {
    const now = nowIso()
    const monday = new Date()
    monday.setHours(0, 0, 0, 0)
    monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7))
    const c: ProductionCase = {
      ...input,
      id: nextId('pc'),
      key: nextKey(db.productionCases.map((x) => x.key), 'PRD', 3),
      status: 'open',
      recurrence: [{ weekOf: monday.toISOString(), count: input.failedUnits }],
      createdAt: now,
      updatedAt: now,
      links: [],
    }
    db.productionCases.push(c)
    recordActivity({ type: 'production_case', id: c.id }, { action: 'created', summary: `Created ${c.key}: ${c.title} (${c.line})` })
    return respond(c)
  },

  setStatus(id: string, to: ProductionCaseStatus, note?: string): Promise<ProductionCase> {
    const c = findOrThrow(db.productionCases, id, 'Production case')
    const from = c.status
    c.status = to
    c.updatedAt = nowIso()
    recordActivity({ type: 'production_case', id }, { action: to === 'closed' ? 'closed' : 'status_changed', from, to, summary: note?.trim() || `Status ${from} → ${to}` })
    return respond(c)
  },

  update(id: string, patch: ProductionCasePatch): Promise<ProductionCase> {
    const c = findOrThrow(db.productionCases, id, 'Production case')
    Object.assign(c, patch, { updatedAt: nowIso() })
    recordActivity({ type: 'production_case', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ').replace('correctiveAction', 'corrective action')}` })
    return respond(c)
  },

  /** Record new failures from the line: adds to this week's recurrence count and the unit totals. */
  logFailures(id: string, failed: number, tested: number): Promise<ProductionCase> {
    const c = findOrThrow(db.productionCases, id, 'Production case')
    if (!(failed >= 0 && tested >= failed && tested > 0)) return Promise.reject(new Error('Tested units must be at least the failed units.'))
    const monday = new Date()
    monday.setHours(0, 0, 0, 0)
    monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7))
    const week = c.recurrence.find((w) => new Date(w.weekOf).toDateString() === monday.toDateString())
    if (week) week.count += failed
    else c.recurrence.push({ weekOf: monday.toISOString(), count: failed })
    c.failedUnits += failed
    c.testedUnits += tested
    c.updatedAt = nowIso()
    recordActivity({ type: 'production_case', id }, { action: 'updated', summary: `Logged ${failed} failed of ${tested} tested` })
    return respond(c)
  },
}
