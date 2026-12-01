import type { EntityRef, ISODate, Issue, Priority, Severity, Task, TaskCategory, Tool } from '@/types'
import { recentActivity, type ActivityItem } from './activityService'
import { db, respond } from './db'
import { AWAITING_VERIFICATION_STATUSES } from './issuesService'
import { activePlanBoards, type PlanBoard } from './validationService'

const DAY_MS = 86_400_000

export interface AttentionItem {
  ref: EntityRef
  key: string
  title: string
  reason: string
  severity?: Severity
  priority: Priority
  dueDate?: ISODate
}

export interface ResumeItem {
  ref: EntityRef
  key: string
  title: string
  category: TaskCategory
  status: Task['status']
  priority: Priority
  resumeNote: string
  pausedAt?: ISODate
  dueDate?: ISODate
}

export interface WaitingItem {
  ref: EntityRef
  key: string
  title: string
  waitingOn: string
  since: ISODate
  kind: 'task' | 'fix'
}

export interface VerificationItem {
  ref: EntityRef
  key: string
  title: string
  severity: Severity
  fixVersion?: string
  status: Issue['status']
  chargerModel: string
}

export interface DeadlineItem {
  ref: EntityRef
  key: string
  title: string
  dueDate: ISODate
  /** 0–1 for test plans; undefined for tasks. */
  progress?: number
  kind: 'plan' | 'task'
}

export interface WorkDay {
  date: ISODate
  planned: number
  unplanned: number
}

export interface IssueRow {
  id: string
  key: string
  title: string
  severity: Severity
  source: Issue['source']
  status: Issue['status']
  updatedAt: ISODate
}

export interface DashboardData {
  generatedAt: ISODate
  kpis: {
    needsAttention: number
    inProgress: number
    waitingOnOthers: number
    awaitingVerification: number
    dueThisWeek: number
  }
  overview: {
    openIssues: number
    criticalFieldProduction: number
    overdue: number
    blockedTasks: number
    executionsPassed: number
    executionsFailed: number
  }
  needsAttention: AttentionItem[]
  resume: ResumeItem[]
  waiting: WaitingItem[]
  awaitingVerification: VerificationItem[]
  deadlines: DeadlineItem[]
  validation: PlanBoard[]
  workload: { days: WorkDay[]; plannedHours: number; unplannedHours: number }
  openIssuesBySeverity: Record<Severity, number>
  topOpenIssues: IssueRow[]
  recentActivity: ActivityItem[]
  quickTools: Tool[]
}

const severityRank: Record<Severity, number> = { critical: 0, major: 1, minor: 2 }
const priorityRank: Record<Priority, number> = { critical: 0, high: 1, medium: 2, low: 3 }

function startOfDay(d: Date): Date {
  const x = new Date(d)
  x.setHours(0, 0, 0, 0)
  return x
}

function daysBetween(a: Date, b: Date): number {
  return Math.round((startOfDay(b).getTime() - startOfDay(a).getTime()) / DAY_MS)
}

function buildDashboard(): DashboardData {
  const now = new Date()
  const today = startOfDay(now)
  const weekAhead = new Date(today.getTime() + 7 * DAY_MS)
  const weekAgo = new Date(today.getTime() - 6 * DAY_MS)

  const openIssues = db.issues.filter((i) => i.status !== 'closed')
  const openTasks = db.tasks.filter((t) => t.status !== 'done')
  const isOverdue = (t: Task) => Boolean(t.dueDate && new Date(t.dueDate) < now)

  // 1. What needs me now?
  const criticalFieldProd = openIssues.filter((i) => i.severity === 'critical' && (i.source === 'field' || i.source === 'production'))
  const releaseBlockers = openIssues.filter((i) => i.severity === 'critical' && i.status === 'reopened' && !criticalFieldProd.includes(i))
  const overdueTasks = openTasks.filter(isOverdue)

  const needsAttention: AttentionItem[] = [
    ...criticalFieldProd.map((i) => ({
      ref: { type: 'issue' as const, id: i.id },
      key: i.key,
      title: i.title,
      reason: `Critical ${i.source} issue`,
      severity: i.severity,
      priority: i.priority,
    })),
    ...releaseBlockers.map((i) => ({
      ref: { type: 'issue' as const, id: i.id },
      key: i.key,
      title: i.title,
      reason: 'Reopened — release blocker',
      severity: i.severity,
      priority: i.priority,
    })),
    ...overdueTasks.map((t) => ({
      ref: { type: 'task' as const, id: t.id },
      key: t.key,
      title: t.title,
      reason: `Overdue by ${daysBetween(new Date(t.dueDate!), now) || '<1'} d`,
      priority: t.priority,
      dueDate: t.dueDate,
    })),
  ].sort((a, b) => priorityRank[a.priority] - priorityRank[b.priority])

  // 2. What did I leave half-done?
  const resume: ResumeItem[] = openTasks
    .filter((t): t is Task & { resumeNote: string } => Boolean(t.resumeNote && t.pausedAt) && (t.status === 'in_progress' || t.status === 'blocked'))
    .sort((a, b) => (b.pausedAt ?? '').localeCompare(a.pausedAt ?? ''))
    .map((t) => ({
      ref: { type: 'task', id: t.id },
      key: t.key,
      title: t.title,
      category: t.category,
      status: t.status,
      priority: t.priority,
      resumeNote: t.resumeNote,
      pausedAt: t.pausedAt,
      dueDate: t.dueDate,
    }))

  // 3. What is waiting on someone else?
  const waiting: WaitingItem[] = [
    ...openTasks
      .filter((t): t is Task & { waitingOn: string } => Boolean(t.waitingOn))
      .map((t) => ({ ref: { type: 'task' as const, id: t.id }, key: t.key, title: t.title, waitingOn: t.waitingOn, since: t.updatedAt, kind: 'task' as const })),
    ...openIssues
      .filter((i) => i.status === 'fix_pending')
      .map((i) => ({ ref: { type: 'issue' as const, id: i.id }, key: i.key, title: i.title, waitingOn: i.owner, since: i.updatedAt, kind: 'fix' as const })),
  ].sort((a, b) => a.since.localeCompare(b.since))

  const awaitingVerification: VerificationItem[] = openIssues
    .filter((i) => AWAITING_VERIFICATION_STATUSES.includes(i.status))
    .sort((a, b) => severityRank[a.severity] - severityRank[b.severity])
    .map((i) => ({
      ref: { type: 'issue', id: i.id },
      key: i.key,
      title: i.title,
      severity: i.severity,
      fixVersion: i.fixVersion,
      status: i.status,
      chargerModel: i.chargerModel,
    }))

  // Upcoming validation deadlines: active plans + validation tasks in the next 14 days.
  const horizon = new Date(today.getTime() + 14 * DAY_MS)
  const planDeadlines: DeadlineItem[] = db.testPlans
    .filter((p) => p.status === 'active' && new Date(p.dueDate) <= horizon)
    .map((p) => {
      const caseIds = db.testSuites.filter((s) => s.planId === p.id).flatMap((s) => s.caseIds)
      const executed = new Set(db.testExecutions.filter((e) => e.planId === p.id && e.result !== 'not_executed').map((e) => e.caseId))
      return { ref: { type: 'test_plan', id: p.id }, key: p.key, title: p.name, dueDate: p.dueDate, progress: caseIds.length ? executed.size / caseIds.length : 0, kind: 'plan' }
    })
  const taskDeadlines: DeadlineItem[] = openTasks
    .filter((t) => t.category === 'validation' && t.dueDate && new Date(t.dueDate) >= today && new Date(t.dueDate) <= horizon)
    .map((t) => ({ ref: { type: 'task', id: t.id }, key: t.key, title: t.title, dueDate: t.dueDate!, kind: 'task' }))
  const deadlines = [...planDeadlines, ...taskDeadlines].sort((a, b) => a.dueDate.localeCompare(b.dueDate))

  // Planned vs unplanned hours, last 7 days.
  const days: WorkDay[] = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(weekAgo.getTime() + i * DAY_MS)
    return { date: d.toISOString(), planned: 0, unplanned: 0 }
  })
  for (const t of db.tasks) {
    for (const entry of t.timeLog) {
      const idx = daysBetween(weekAgo, new Date(entry.date))
      if (idx >= 0 && idx < 7) days[idx][t.planned ? 'planned' : 'unplanned'] += entry.hours
    }
  }

  const recentExecutions = db.testExecutions.filter((e) => e.executedAt && new Date(e.executedAt) >= weekAgo)
  const openIssuesBySeverity: Record<Severity, number> = { critical: 0, major: 0, minor: 0 }
  for (const i of openIssues) openIssuesBySeverity[i.severity] += 1

  const dueThisWeek =
    openTasks.filter((t) => t.dueDate && new Date(t.dueDate) >= now && new Date(t.dueDate) < weekAhead).length +
    db.testPlans.filter((p) => p.status === 'active' && new Date(p.dueDate) >= now && new Date(p.dueDate) < weekAhead).length

  return {
    generatedAt: now.toISOString(),
    kpis: {
      needsAttention: needsAttention.length,
      inProgress: openTasks.filter((t) => t.status === 'in_progress').length,
      waitingOnOthers: waiting.length,
      awaitingVerification: awaitingVerification.length,
      dueThisWeek,
    },
    overview: {
      openIssues: openIssues.length,
      criticalFieldProduction: criticalFieldProd.length,
      overdue: overdueTasks.length,
      blockedTasks: openTasks.filter((t) => t.status === 'blocked').length,
      executionsPassed: recentExecutions.filter((e) => e.result === 'pass').length,
      executionsFailed: recentExecutions.filter((e) => e.result === 'fail').length,
    },
    needsAttention,
    resume,
    waiting,
    awaitingVerification,
    deadlines,
    validation: activePlanBoards(),
    workload: {
      days,
      plannedHours: days.reduce((n, d) => n + d.planned, 0),
      unplannedHours: days.reduce((n, d) => n + d.unplanned, 0),
    },
    openIssuesBySeverity,
    topOpenIssues: [...openIssues]
      .sort((a, b) => severityRank[a.severity] - severityRank[b.severity] || b.updatedAt.localeCompare(a.updatedAt))
      .slice(0, 6)
      .map((i) => ({ id: i.id, key: i.key, title: i.title, severity: i.severity, source: i.source, status: i.status, updatedAt: i.updatedAt })),
    recentActivity: recentActivity(10),
    quickTools: db.tools.filter((t) => t.quickAccess && !t.hidden),
  }
}

export const dashboardService = {
  get(): Promise<DashboardData> {
    return respond(buildDashboard())
  },
}
