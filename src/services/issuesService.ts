import type { Issue, IssueSource, IssueStatus, Severity } from '@/types'
import { addBacklinks, db, findOrThrow, matchesText, nextId, nextKey, nowIso, paginate, recordActivity, respond, type Page, type PageQuery } from './db'

export interface IssueQuery extends PageQuery {
  source?: IssueSource | IssueSource[]
  status?: IssueStatus | IssueStatus[]
  severity?: Severity | Severity[]
  owner?: string
  /** Exclude closed issues. */
  openOnly?: boolean
  search?: string
}

export const OPEN_ISSUE_STATUSES: IssueStatus[] = ['new', 'investigating', 'fix_pending', 'fix_available', 'verifying', 'reopened']

/** Main lifecycle path, for the progress stepper. `reopened` is a loop back, not a stage. */
export const ISSUE_LIFECYCLE: IssueStatus[] = ['new', 'investigating', 'fix_pending', 'fix_available', 'verifying', 'closed']

/** Allowed status changes. The service rejects anything else. */
export const ISSUE_TRANSITIONS: Record<IssueStatus, IssueStatus[]> = {
  new: ['investigating', 'closed'],
  investigating: ['fix_pending', 'closed'],
  fix_pending: ['fix_available', 'investigating'],
  fix_available: ['verifying'],
  verifying: ['closed', 'reopened'],
  closed: ['reopened'],
  reopened: ['investigating', 'fix_pending'],
}
export const AWAITING_VERIFICATION_STATUSES: IssueStatus[] = ['fix_available', 'verifying']

const asArray = <T>(v: T | T[] | undefined): T[] | undefined => (v === undefined ? undefined : Array.isArray(v) ? v : [v])

const severityRank: Record<Severity, number> = { critical: 0, major: 1, minor: 2 }

function filterIssues(q: IssueQuery): Issue[] {
  const sources = asArray(q.source)
  const statuses = asArray(q.status)
  const severities = asArray(q.severity)
  return db.issues
    .filter((i) => !sources || sources.includes(i.source))
    .filter((i) => !statuses || statuses.includes(i.status))
    .filter((i) => !severities || severities.includes(i.severity))
    .filter((i) => !q.owner || i.owner === q.owner)
    .filter((i) => !q.openOnly || i.status !== 'closed')
    .filter((i) => matchesText(q.search, i.key, i.title, i.description, i.chargerModel, i.firmwareVersion, ...i.tags))
    .sort((a, b) => severityRank[a.severity] - severityRank[b.severity] || b.updatedAt.localeCompare(a.updatedAt))
}

export type NewIssue = Omit<Issue, 'id' | 'key' | 'createdAt' | 'updatedAt' | 'status' | 'evidence' | 'actions'> &
  Partial<Pick<Issue, 'evidence' | 'actions'>>

export const issuesService = {
  list(query: IssueQuery = {}): Promise<Page<Issue>> {
    return respond(paginate(filterIssues(query), query))
  },

  /** Counts per source for the same filters (ignoring source), for the lens tabs. */
  countBySource(query: IssueQuery = {}): Promise<Record<IssueSource | 'all', number>> {
    const items = filterIssues({ ...query, source: undefined })
    const counts: Record<IssueSource | 'all', number> = { all: items.length, validation: 0, production: 0, field: 0, other: 0 }
    for (const i of items) counts[i.source] += 1
    return respond(counts)
  },

  get(id: string): Promise<Issue> {
    return respond(findOrThrow(db.issues, id, 'Issue'))
  },

  create(input: NewIssue): Promise<Issue> {
    const now = nowIso()
    const issue: Issue = { evidence: [], actions: [], ...input, id: nextId('iss'), key: nextKey(db.issues.map((i) => i.key), 'ISS'), status: 'new', createdAt: now, updatedAt: now }
    db.issues.push(issue)
    addBacklinks({ type: 'issue', id: issue.id }, issue.links)
    recordActivity({ type: 'issue', id: issue.id }, { action: 'created', summary: `Created ${issue.key}: ${issue.title}` })
    return respond(issue)
  },

  update(id: string, patch: Partial<Omit<Issue, 'id' | 'key' | 'createdAt' | 'status'>>): Promise<Issue> {
    const issue = findOrThrow(db.issues, id, 'Issue')
    Object.assign(issue, patch, { updatedAt: nowIso() })
    recordActivity({ type: 'issue', id }, { action: 'updated', summary: `Updated ${Object.keys(patch).join(', ')}` })
    return respond(issue)
  },

  toggleAction(id: string, actionId: string): Promise<Issue> {
    const issue = findOrThrow(db.issues, id, 'Issue')
    const action = findOrThrow(issue.actions, actionId, 'Action')
    action.done = !action.done
    issue.updatedAt = nowIso()
    recordActivity({ type: 'issue', id }, { action: 'updated', summary: `${action.done ? 'Completed' : 'Reopened'} action: ${action.text}` })
    return respond(issue)
  },

  /**
   * Moves an issue through its lifecycle. The UI should prompt for a KnowledgeEntry
   * when `to === 'closed'` (see UX principles).
   */
  changeStatus(id: string, to: IssueStatus, note?: string): Promise<Issue> {
    const issue = findOrThrow(db.issues, id, 'Issue')
    const from = issue.status
    if (!ISSUE_TRANSITIONS[from].includes(to)) {
      return Promise.reject(new Error(`Invalid transition for ${issue.key}: ${from} → ${to}`))
    }
    issue.status = to
    issue.updatedAt = nowIso()
    if (to === 'closed') issue.closedAt = issue.updatedAt
    const action = to === 'closed' ? 'closed' : to === 'reopened' ? 'reopened' : 'status_changed'
    recordActivity({ type: 'issue', id }, { action, from, to, summary: note ?? `Status ${from} → ${to}` })
    return respond(issue)
  },
}
