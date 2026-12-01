import type { ExecutionResult, Issue, KnowledgeEntry, Priority, Task, TestCase } from '@/types'
import { db, respond } from './db'

export interface RecurringTopic {
  tag: string
  issues: Pick<Issue, 'id' | 'key' | 'title' | 'status'>[]
}

export interface AutomationCandidate {
  testCase: TestCase
  latestResult: ExecutionResult
  /** Times this case has been run by hand. */
  manualRuns: number
}

export interface WeekLoad {
  weekOf: string
  plannedHours: number
  unplannedHours: number
}

export interface LearningOverview {
  learningTasks: Task[]
  /** Closed issues with no linked knowledge entry: investigations that may be repeated. */
  knowledgeGaps: Pick<Issue, 'id' | 'key' | 'title' | 'closedAt' | 'rootCause'>[]
  recurring: RecurringTopic[]
  automationCandidates: AutomationCandidate[]
  lessons: KnowledgeEntry[]
  weeklyLoad: WeekLoad[]
}

const priorityRank: Record<Priority, number> = { critical: 0, high: 1, medium: 2, low: 3 }

function mondayOf(d: Date): Date {
  const m = new Date(d)
  m.setHours(0, 0, 0, 0)
  m.setDate(m.getDate() - ((m.getDay() + 6) % 7))
  return m
}

/** Improvement signals derived from the rest of the data, so the module stays actionable rather than a reading list. */
export const learningService = {
  overview(): Promise<LearningOverview> {
    const learningTasks = db.tasks
      .filter((t) => t.category === 'learning' && t.status !== 'done')
      .sort((a, b) => (a.dueDate ?? '9').localeCompare(b.dueDate ?? '9'))

    const knowledgeGaps = db.issues
      .filter((i) => i.status === 'closed' && !i.links.some((l) => l.type === 'knowledge'))
      .map(({ id, key, title, closedAt, rootCause }) => ({ id, key, title, closedAt, rootCause }))

    const byTag = new Map<string, RecurringTopic['issues']>()
    for (const i of db.issues) {
      for (const tag of i.tags) byTag.set(tag, [...(byTag.get(tag) ?? []), { id: i.id, key: i.key, title: i.title, status: i.status }])
    }
    const recurring = [...byTag.entries()]
      .filter(([, issues]) => issues.length >= 2)
      .map(([tag, issues]) => ({ tag, issues }))
      .sort((a, b) => b.issues.length - a.issues.length)

    const automationCandidates = db.testCases
      .filter((c) => !c.automated && (c.regression || c.priority === 'critical'))
      .map((testCase) => {
        const runs = db.testExecutions.filter((e) => e.caseId === testCase.id && e.executedAt)
        const latest = runs.sort((a, b) => (b.executedAt ?? '').localeCompare(a.executedAt ?? ''))[0]
        return { testCase, latestResult: latest?.result ?? 'not_executed', manualRuns: runs.length }
      })
      .sort((a, b) => Number(b.testCase.regression) - Number(a.testCase.regression) || priorityRank[a.testCase.priority] - priorityRank[b.testCase.priority])

    const lessons = db.knowledge
      .filter((k) => k.type === 'lesson' || k.type === 'rca')
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
      .slice(0, 6)

    const thisMonday = mondayOf(new Date())
    const weeklyLoad: WeekLoad[] = [3, 2, 1, 0].map((back) => {
      const start = new Date(thisMonday)
      start.setDate(start.getDate() - 7 * back)
      const end = new Date(start)
      end.setDate(end.getDate() + 7)
      let plannedHours = 0
      let unplannedHours = 0
      for (const t of db.tasks)
        for (const e of t.timeLog) {
          const d = new Date(e.date)
          if (d < start || d >= end) continue
          if (t.planned) plannedHours += e.hours
          else unplannedHours += e.hours
        }
      return { weekOf: start.toISOString(), plannedHours, unplannedHours }
    })

    return respond({ learningTasks, knowledgeGaps, recurring, automationCandidates, lessons, weeklyLoad })
  },
}
