import {
  BookOpen,
  Bot,
  ClipboardCheck,
  Factory,
  Gauge,
  GraduationCap,
  LayoutDashboard,
  ListTodo,
  MapPin,
  Bug,
  Wrench,
  type LucideIcon,
} from 'lucide-react'

export type ModuleId =
  | 'dashboard'
  | 'tasks'
  | 'issues'
  | 'validation'
  | 'production'
  | 'field'
  | 'knowledge'
  | 'tools'
  | 'automation'
  | 'energy'
  | 'learning'

export interface NavModule {
  id: ModuleId
  label: string
  path: string
  icon: LucideIcon
  /** One-line purpose, shown in page headers and the command palette. */
  description: string
}

export interface NavGroup {
  label: string
  items: NavModule[]
}

/** Single source of truth for sidebar order, routes and command-palette entries. */
export const NAV_GROUPS: NavGroup[] = [
  {
    label: 'Today',
    items: [
      {
        id: 'dashboard',
        label: 'Dashboard',
        path: '/',
        icon: LayoutDashboard,
        description: 'What needs you now, what you left half-done, and what is waiting on others.',
      },
      {
        id: 'tasks',
        label: 'My Tasks',
        path: '/tasks',
        icon: ListTodo,
        description: 'Planned and unplanned work, with resume notes for anything you paused.',
      },
    ],
  },
  {
    label: 'Work',
    items: [
      {
        id: 'issues',
        label: 'Issues',
        path: '/issues',
        icon: Bug,
        description: 'Every bug from validation, production and the field, from discovery to closure.',
      },
      {
        id: 'validation',
        label: 'Validation',
        path: '/validation',
        icon: ClipboardCheck,
        description: 'Test plans, suites, cases, executions and release sign-off.',
      },
      {
        id: 'production',
        label: 'Production Support',
        path: '/production',
        icon: Factory,
        description: 'Line failures, recurrence tracking and corrective actions.',
      },
      {
        id: 'field',
        label: 'Field Issues',
        path: '/field',
        icon: MapPin,
        description: 'Site investigations, field conditions, collected logs and resolutions.',
      },
      {
        id: 'automation',
        label: 'Test Automation',
        path: '/automation',
        icon: Bot,
        description: 'Automation scripts, scenario coverage and execution history.',
      },
      {
        id: 'energy',
        label: 'Energy Meter',
        path: '/energy-meter',
        icon: Gauge,
        description: 'Live readings from a Carlo Gavazzi or Selec energy meter over RS485 / Modbus RTU.',
      },
    ],
  },
  {
    label: 'Reference',
    items: [
      {
        id: 'knowledge',
        label: 'Knowledge Base',
        path: '/knowledge',
        icon: BookOpen,
        description: 'RCAs, known issues, troubleshooting guides and firmware behaviour.',
      },
      {
        id: 'tools',
        label: 'Tools & Utilities',
        path: '/tools',
        icon: Wrench,
        description: 'Documented and integrated tools for test, debug and analysis.',
      },
      {
        id: 'learning',
        label: 'Learning & Improvement',
        path: '/learning',
        icon: GraduationCap,
        description: 'Lessons learned, skills to build and process improvements.',
      },
    ],
  },
]

export const NAV_MODULES: NavModule[] = NAV_GROUPS.flatMap((g) => g.items)

export function getModule(id: ModuleId): NavModule {
  const mod = NAV_MODULES.find((m) => m.id === id)
  if (!mod) throw new Error(`Unknown module: ${id}`)
  return mod
}
