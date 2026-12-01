import type { LucideIcon } from 'lucide-react'
import { Inbox } from 'lucide-react'

interface EmptyStateProps {
  message: string
  icon?: LucideIcon
}

export function EmptyState({ message, icon: Icon = Inbox }: EmptyStateProps) {
  return (
    <div className="flex h-full min-h-28 flex-col items-center justify-center gap-2 text-center text-xs text-fg-subtle">
      <Icon className="size-6 text-border-strong" strokeWidth={1.5} aria-hidden />
      {message}
    </div>
  )
}
