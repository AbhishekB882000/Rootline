import type { EntityRef, EntityType } from '@/types'

export const ENTITY_LABEL: Record<EntityType, string> = {
  task: 'Task',
  issue: 'Issue',
  test_plan: 'Test plan',
  test_suite: 'Test suite',
  test_case: 'Test case',
  test_execution: 'Execution',
  field_case: 'Field case',
  production_case: 'Production case',
  knowledge: 'Knowledge',
  tool: 'Tool',
  automation_script: 'Automation',
}

/** Route for a record's detail view. Detail routes are `/<module>/:id`. */
export function entityPath({ type, id }: EntityRef): string {
  switch (type) {
    case 'task':
      return `/tasks/${id}`
    case 'issue':
      return `/issues/${id}`
    case 'test_plan':
    case 'test_suite':
    case 'test_case':
    case 'test_execution':
      return `/validation/${id}`
    case 'field_case':
      return `/field/${id}`
    case 'production_case':
      return `/production/${id}`
    case 'knowledge':
      return `/knowledge/${id}`
    case 'tool':
      return `/tools/${id}`
    case 'automation_script':
      return `/automation/${id}`
  }
}
