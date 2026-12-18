import { Suspense, useEffect, useState } from 'react'
import { Outlet } from 'react-router'
import { readStored, writeStored } from '@/lib/storage'
import { STORAGE_KEYS } from '@/config'
import { Sidebar } from './Sidebar'
import { Topbar } from './Topbar'
import { CommandPalette } from './CommandPalette'
import { PersistentBanners } from './PersistentBanners'
import { StoreDialogs } from '@/features/agent/StoreDialogs'

const COLLAPSE_KEY = STORAGE_KEYS.sidebar
const desktopQuery = '(min-width: 768px)'

function PageLoading() {
  return <div className="h-8 w-48 animate-pulse rounded-md bg-surface-2" aria-label="Loading" />
}

export function AppShell() {
  const [collapsed, setCollapsed] = useState(() => readStored(COLLAPSE_KEY, ['collapsed', 'expanded'], 'expanded') === 'collapsed')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)

  useEffect(() => {
    writeStored(COLLAPSE_KEY, collapsed ? 'collapsed' : 'expanded')
  }, [collapsed])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((open) => !open)
      } else if (e.key === 'Escape') {
        setMobileNavOpen(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  // Hamburger collapses the sidebar on desktop and opens the drawer on mobile.
  const toggleNav = () => {
    if (window.matchMedia(desktopQuery).matches) setCollapsed((c) => !c)
    else setMobileNavOpen((o) => !o)
  }

  return (
    <div className="flex h-full flex-col">
      <Topbar onToggleNav={toggleNav} onOpenCommandPalette={() => setPaletteOpen(true)} />
      <PersistentBanners />
      <div className="flex min-h-0 flex-1">
        <Sidebar collapsed={collapsed} mobileOpen={mobileNavOpen} onCloseMobile={() => setMobileNavOpen(false)} />
        <main className="min-w-0 flex-1 overflow-y-auto bg-bg">
          <div className="mx-auto w-full max-w-[1800px] px-3 py-3 md:px-4">
            <Suspense fallback={<PageLoading />}>
              <Outlet />
            </Suspense>
          </div>
        </main>
      </div>
      {paletteOpen && <CommandPalette onClose={() => setPaletteOpen(false)} />}
      <StoreDialogs />
    </div>
  )
}
