import { NavLink } from 'react-router'
import { NAV_GROUPS } from '@/config/navigation'
import { APP_VERSION } from '@/config'
import { cn } from '@/lib/cn'

interface SidebarProps {
  collapsed: boolean
  mobileOpen: boolean
  onCloseMobile: () => void
}

export function Sidebar({ collapsed, mobileOpen, onCloseMobile }: SidebarProps) {
  return (
    <>
      {/* Mobile backdrop */}
      <div
        className={cn('fixed inset-0 top-11 z-30 bg-black/40 md:hidden', mobileOpen ? 'block' : 'hidden')}
        onClick={onCloseMobile}
        aria-hidden
      />
      <aside
        className={cn(
          'fixed bottom-0 left-0 top-11 z-40 flex w-56 flex-col border-r border-border bg-sidebar transition-[width,transform,visibility] duration-200',
          'md:visible md:static md:translate-x-0',
          // Off-screen on phones is not enough: `invisible` also takes the closed drawer's links
          // out of the Tab order and the accessibility tree (the slide still animates).
          mobileOpen ? 'translate-x-0' : 'invisible -translate-x-full',
          collapsed && 'md:w-14',
        )}
        aria-label="Primary"
      >
        <nav className="flex-1 overflow-y-auto py-2">
          {NAV_GROUPS.map((group, gi) => (
            <ul key={group.label} className={cn('space-y-px px-2', gi > 0 && 'mt-2 border-t border-border pt-2')} aria-label={group.label}>
              {group.items.map(({ id, label, path, icon: Icon }) => (
                <li key={id}>
                  <NavLink
                    to={path}
                    end={path === '/'}
                    onClick={onCloseMobile}
                    title={collapsed ? label : undefined}
                    className={({ isActive }) =>
                      cn(
                        'group flex h-[33px] items-center gap-3 rounded-md px-2.5 text-sm transition-colors',
                        collapsed && 'md:justify-center md:px-0',
                        isActive ? 'bg-sidebar-active font-semibold text-fg' : 'text-fg hover:bg-surface-2',
                      )
                    }
                  >
                    {({ isActive }) => (
                      <>
                        <Icon
                          className={cn('size-[18px] shrink-0', isActive ? 'text-accent' : 'text-fg-muted group-hover:text-fg')}
                          strokeWidth={isActive ? 2.25 : 1.75}
                          aria-hidden
                        />
                        <span className={cn('truncate', collapsed && 'md:sr-only')}>{label}</span>
                      </>
                    )}
                  </NavLink>
                </li>
              ))}
            </ul>
          ))}
        </nav>
        <p className={cn('shrink-0 px-4 py-2 text-2xs text-fg-subtle', collapsed && 'md:hidden')}>Rootline v{APP_VERSION}</p>
      </aside>
    </>
  )
}
