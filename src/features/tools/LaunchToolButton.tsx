import { useEffect } from 'react'
import { Check, Loader2, Play } from 'lucide-react'
import type { Tool } from '@/types'
import { canLaunch } from '@/services'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { useLaunchTool } from './hooks'

/** Starts the tool's launcher on this PC through the local portal server; shows the outcome inline. */
export function LaunchToolButton({ tool, className }: { tool: Tool; className?: string }) {
  const launch = useLaunchTool()
  const { isSuccess, reset } = launch
  const enabled = canLaunch(tool)

  useEffect(() => {
    if (!isSuccess) return
    const timer = setTimeout(reset, 4000)
    return () => clearTimeout(timer)
  }, [isSuccess, reset])

  const title = !tool.launcher
    ? 'Add a launcher (e.g. a .bat file) to start this tool from the portal'
    : !enabled
      ? 'Documented only. Set Integration to Integrated to start it from the portal'
      : `Start ${tool.launcher} on this PC`

  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      {launch.isError && (
        <span role="alert" className="max-w-md text-right text-2xs leading-snug text-danger-ink">
          {launch.error.message}
        </span>
      )}
      {isSuccess && (
        <span role="status" className="text-2xs text-success-ink">
          Started in a new window
        </span>
      )}
      <Button size="sm" variant="primary" disabled={!enabled || launch.isPending} title={title} onClick={() => launch.mutate(tool.id)}>
        {launch.isPending ? (
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
        ) : isSuccess ? (
          <Check className="size-3.5" aria-hidden />
        ) : (
          <Play className="size-3.5" aria-hidden />
        )}
        {launch.isPending ? 'Launching…' : 'Launch'}
      </Button>
    </span>
  )
}
