import { lazy, type ComponentType, type LazyExoticComponent } from 'react'
import { createBrowserRouter, type RouteObject } from 'react-router'
import { AppShell } from '@/components/layout/AppShell'
import { NAV_MODULES, type ModuleId } from '@/config/navigation'
import NotFoundPage from '@/features/not-found/NotFoundPage'

/** Each module is code-split so the shell loads fast as modules grow. */
const pages: Record<ModuleId, LazyExoticComponent<ComponentType>> = {
  dashboard: lazy(() => import('@/features/dashboard/DashboardPage')),
  tasks: lazy(() => import('@/features/tasks/TasksPage')),
  issues: lazy(() => import('@/features/issues/IssuesPage')),
  validation: lazy(() => import('@/features/validation/ValidationPage')),
  production: lazy(() => import('@/features/production/ProductionPage')),
  field: lazy(() => import('@/features/field/FieldPage')),
  knowledge: lazy(() => import('@/features/knowledge/KnowledgePage')),
  tools: lazy(() => import('@/features/tools/ToolsPage')),
  automation: lazy(() => import('@/features/automation/AutomationPage')),
  energy: lazy(() => import('@/features/energy-meter/EnergyMeterPage')),
  learning: lazy(() => import('@/features/learning/LearningPage')),
}
/** Pages outside the module navigation (reached from the user menu). */
const other = { settings: lazy(() => import('@/features/settings/SettingsPage')) }

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      ...NAV_MODULES.flatMap(({ id, path }): RouteObject[] => {
        const Page = pages[id]
        if (path === '/') return [{ index: true, element: <Page /> }]
        // `/<module>/:id` opens a record; the module page reads the id and shows its detail view.
        return [
          { path: path.slice(1), element: <Page /> },
          { path: `${path.slice(1)}/:id`, element: <Page /> },
        ]
      }),
      { path: 'settings', element: <other.settings /> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
])
