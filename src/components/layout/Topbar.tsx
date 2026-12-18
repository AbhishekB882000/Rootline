import { Menu, Plus, Search } from 'lucide-react'
import { Link } from 'react-router'
import { ThemeToggle } from './ThemeToggle'
import { UserMenu } from './UserMenu'

interface TopbarProps {
  onToggleNav: () => void
  onOpenCommandPalette: () => void
}

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

/** Dark navy app bar (same in both themes), modelled on Harmony Connect. */
export function Topbar({ onToggleNav, onOpenCommandPalette }: TopbarProps) {
  return (
    <header className="flex h-11 shrink-0 items-center gap-3 bg-topbar px-3 text-topbar-fg">
      <button
        type="button"
        onClick={onToggleNav}
        className="flex size-8 items-center justify-center rounded-md hover:bg-topbar-hover"
        aria-label="Toggle navigation"
      >
        <Menu className="size-[18px]" />
      </button>

      <Link to="/" className="flex shrink-0 items-center gap-2.5" aria-label="Rootline home">
        <img src="/exicom-logo-white.png" alt="Exicom" className="h-[22px] w-auto" />
        <span className="hidden h-4 w-px bg-white/25 sm:block" aria-hidden />
        <span className="hidden text-[15px] leading-none sm:block">
          <span className="font-semibold">rootline</span> <span className="font-normal text-topbar-muted">validation</span>
        </span>
      </Link>

      <button
        type="button"
        onClick={onOpenCommandPalette}
        className="mx-auto hidden h-7 w-full max-w-sm items-center gap-2 rounded-full bg-white/8 px-3 text-xs text-topbar-muted ring-1 ring-white/10 transition-colors hover:bg-white/12 md:flex"
      >
        <Search className="size-3.5 shrink-0" aria-hidden />
        <span className="truncate">Search issues, tasks, knowledge…</span>
        <span className="ml-auto rounded bg-white/10 px-1.5 py-px text-2xs font-medium">{isMac ? '⌘K' : 'Ctrl K'}</span>
      </button>

      <div className="ml-auto flex items-center gap-1.5 md:ml-0">
        <button
          type="button"
          onClick={onOpenCommandPalette}
          className="flex size-8 items-center justify-center rounded-md hover:bg-topbar-hover md:hidden"
          aria-label="Search"
        >
          <Search className="size-4" />
        </button>
        <button
          type="button"
          onClick={onOpenCommandPalette}
          className="flex h-7 items-center gap-1 rounded-full bg-white/10 px-3 text-xs font-semibold ring-1 ring-white/15 transition-colors hover:bg-white/15"
          title="Quick create"
          aria-label="Quick create"
        >
          <Plus className="size-3.5" aria-hidden />
          <span className="hidden sm:inline">Quick Create</span>
        </button>
        <ThemeToggle />
        <UserMenu />
      </div>
    </header>
  )
}
