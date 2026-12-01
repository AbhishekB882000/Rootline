import type { QueryClient } from '@tanstack/react-query'
import type { EntityRef } from '@/types'
import type { IssueQuery, TaskQuery } from '@/services'

/** All TanStack Query keys in one place, so mutations can invalidate precisely. */
export const queryKeys = {
  dashboard: ['dashboard'] as const,
  issues: (q?: IssueQuery) => (q ? (['issues', q] as const) : (['issues'] as const)),
  issue: (id: string) => ['issue', id] as const,
  tasks: (q?: TaskQuery) => (q ? (['tasks', q] as const) : (['tasks'] as const)),
  taskCounts: (q: TaskQuery) => ['tasks', 'counts', q] as const,
  activeTask: ['tasks', 'active'] as const,
  taskWeek: ['tasks', 'week'] as const,
  task: (id: string) => ['task', id] as const,
  links: (refs: EntityRef[]) => ['links', refs] as const,
  activity: (ref: EntityRef) => ['activity', ref.type, ref.id] as const,
  search: (q: string) => ['search', q] as const,
  chargerModels: ['charger-models'] as const,
  owners: ['owners'] as const,
}

/** Records are interlinked, so a change can affect lists, details, links, timelines and the dashboard. */
export function invalidateRecords(client: QueryClient): Promise<void> {
  const prefixes = ['issues', 'issue', 'links', 'activity', 'dashboard', 'search', 'knowledge', 'tasks', 'task', 'validation', 'field', 'production', 'tools', 'automation', 'charger-models', 'owners']
  return Promise.all(prefixes.map((p) => client.invalidateQueries({ queryKey: [p] }))).then(() => undefined)
}
