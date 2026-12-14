import { useEffect } from 'react'
import { Check, Loader2, Play, Square } from 'lucide-react'
import type { Tool } from '@/types'
import { agentToolFor, canLaunch } from '@/services'
import { AlreadyRunning } from '@/services/agentClient'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { OpenToolButton } from '@/components/ui/OpenToolButton'
import { cn } from '@/lib/cn'
import { launchBlockedMessage } from '@/features/agent/agentState'
import { useAgentTools, useSync } from '@/features/agent/hooks'
import { useLaunchTool, useStopTool } from './hooks'

/**
 * Starts, opens and stops a tool on this PC through the Rootline agent (both the hosted and the
 * local portal). The connection chip on the page says what to do when the agent can't be used.
 */
export function LaunchToolButton({ tool, className }: { tool: Tool; className?: string }) {
  const { agent } = useSync()
  const { data: agentTools } = useAgentTools()
  const launch = useLaunchTool()
  const stop = useStopTool()
  const { isSuccess, reset } = launch

  useEffect(() => {
    if (!isSuccess) return
    const timer = setTimeout(reset, 4000)
    return () => clearTimeout(timer)
  }, [isSuccess, reset])

  const launchable = canLaunch(tool)
  const at = agentToolFor(tool, agentTools)
  const blocked = launchBlockedMessage(agent)
  const reason = !launchable
    ? 'Only the Rootline tools in Test_Automation can be started from the portal'
    : blocked
      ? blocked
      : !agentTools
        ? 'Checking the tools on this PC…'
        : !at
          ? 'This tool is not in Test_Automation\\tools.json on this PC'
          : !at.installed
            ? 'Not installed on this PC'
            : null
  const runningUrl = at?.running ? at.url : launch.error instanceof AlreadyRunning ? launch.error.url : null

  if (at?.running) {
    return (
      <span className={cn('inline-flex items-center gap-2', className)}>
        {stop.isError && (
          <span role="alert" className="max-w-md text-right text-2xs leading-snug text-danger-ink">
            {stop.error.message}
          </span>
        )}
        <Badge tone="success">Running</Badge>
        {runningUrl && <OpenToolButton url={runningUrl} label="Open" />}
        <Button size="sm" disabled={stop.isPending} title={`Stop ${tool.name} (it closes itself; forced after 10 s)`} onClick={() => stop.mutate(tool.id)}>
          {stop.isPending ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Square className="size-3.5" aria-hidden />}
          {stop.isPending ? 'Stopping…' : 'Stop'}
        </Button>
      </span>
    )
  }

  const errorText = launch.isError && !(launch.error instanceof AlreadyRunning) ? `${launch.error.message} ${(launch.error as Error & { fix?: string }).fix ?? ''}`.trim() : ''
  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      {errorText && (
        <span role="alert" className="max-w-md text-right text-2xs leading-snug text-danger-ink">
          {errorText}
        </span>
      )}
      {launch.error instanceof AlreadyRunning && (
        <span role="status" className="text-2xs text-fg-muted">
          Already running
        </span>
      )}
      {runningUrl && <OpenToolButton url={runningUrl} label="Open" />}
      {isSuccess && (
        <span role="status" className="text-2xs text-success-ink">
          Started in a new window
        </span>
      )}
      <Button size="sm" variant="primary" disabled={reason !== null || launch.isPending} title={reason ?? `Start ${tool.name} on this PC`} onClick={() => launch.mutate(tool.id)}>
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
