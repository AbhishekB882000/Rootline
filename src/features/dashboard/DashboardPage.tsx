import { Link } from 'react-router'
import { AlertTriangle, CalendarClock, Hourglass, PlayCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { KpiCard } from '@/components/ui/KpiCard'
import { Panel } from '@/components/ui/Panel'
import { SeverityTile } from '@/components/ui/SeverityTile'
import { StatTile } from '@/components/ui/StatTile'
import { relativeTime } from '@/lib/format'
import { cn } from '@/lib/cn'
import { useDashboard } from './useDashboard'
import { WorkloadChart, WorkloadLegend } from './WorkloadChart'
import {
  ActivityFeed,
  AttentionList,
  DashboardError,
  DeadlineList,
  OpenIssuesTable,
  QuickTools,
  ResumeList,
  ValidationBoards,
  VerificationList,
  WaitingList,
} from './widgets'

function DashboardSkeleton() {
  return (
    <div className="space-y-3" aria-label="Loading dashboard">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        {Array.from({ length: 5 }, (_, i) => (
          <div key={i} className="h-[86px] animate-pulse rounded-lg bg-surface-2" />
        ))}
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        {Array.from({ length: 4 }, (_, i) => (
          <div key={i} className="h-56 animate-pulse rounded-md bg-surface-2" />
        ))}
      </div>
    </div>
  )
}

/**
 * Morning view. Answers, in order: what needs me now, what did I leave half-done,
 * what is waiting on someone else. Summary stats come last.
 */
export default function DashboardPage() {
  const { data, isPending, isError, refetch, isFetching, dataUpdatedAt } = useDashboard()

  const header = (
    <PageHeader
      title="Dashboard"
      meta={
        <span className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => refetch()}
            className="flex h-6 items-center gap-1.5 rounded-sm border border-accent px-2 text-2xs font-medium text-accent-strong hover:bg-accent-soft"
          >
            <RefreshCw className={cn('size-3', isFetching && 'animate-spin')} aria-hidden />
            Refresh
          </button>
          {dataUpdatedAt > 0 && <span>Refreshed {relativeTime(new Date(dataUpdatedAt).toISOString())} · auto every 1 min</span>}
        </span>
      }
    />
  )

  if (isPending) return (<>{header}<DashboardSkeleton /></>)
  if (isError) return (<>{header}<DashboardError onRetry={() => refetch()} /></>)

  const { kpis, overview } = data

  return (
    <>
      {header}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard label="Needs Attention" value={kpis.needsAttention} icon={AlertTriangle} to="/issues?severity=critical" />
        <KpiCard label="In Progress" value={kpis.inProgress} icon={PlayCircle} to="/tasks" />
        <KpiCard label="Waiting on Others" value={kpis.waitingOnOthers} icon={Hourglass} to="/tasks?view=waiting" />
        <KpiCard label="Awaiting Verification" value={kpis.awaitingVerification} icon={ShieldCheck} to="/issues?status=fix_available%2Cverifying" />
        <KpiCard label="Due This Week" value={kpis.dueThisWeek} icon={CalendarClock} to="/validation" />
      </div>

      {/* 1. What needs me now? */}
      <div className="mt-3 grid gap-3 xl:grid-cols-2">
        <Panel title="Needs Attention Now" info="Critical field/production issues, reopened release blockers and overdue items">
          <AttentionList items={data.needsAttention} />
        </Panel>
        <Panel title="Open Issues" info="All sources, most severe first">
          <div className="mb-3 grid grid-cols-4 gap-2">
            <SeverityTile label="Total" value={overview.openIssues} tone="neutral" />
            <SeverityTile label="Critical" value={data.openIssuesBySeverity.critical} tone="danger" />
            <SeverityTile label="Major" value={data.openIssuesBySeverity.major} tone="major" />
            <SeverityTile label="Minor" value={data.openIssuesBySeverity.minor} tone="warning" />
          </div>
          <OpenIssuesTable rows={data.topOpenIssues} />
        </Panel>
      </div>

      {/* 2. What did I leave half-done?  3. What is waiting on someone else? */}
      <div className="mt-3 grid gap-3 xl:grid-cols-2">
        <Panel title="Resume Where You Left Off" info="In-progress and blocked tasks with their resume notes">
          <ResumeList items={data.resume} />
        </Panel>
        <Panel title="Waiting on Others" info="Tasks waiting on a person/team and issues waiting on a fix">
          <WaitingList items={data.waiting} />
        </Panel>
      </div>

      <Panel
        title="Validation Test Suites"
        info="Active test plans: latest result per case. Click a suite to see its cases."
        className="mt-3"
        actions={
          <Link to="/validation" className="text-2xs font-medium text-accent-strong hover:underline">
            Open Validation
          </Link>
        }
      >
        <ValidationBoards boards={data.validation} />
      </Panel>

      <div className="mt-3 grid gap-3 xl:grid-cols-2">
        <Panel title="Bugs Awaiting Verification" info="Fix available or under retest">
          <VerificationList items={data.awaitingVerification} />
        </Panel>
        <Panel title="Upcoming Validation Deadlines" info="Active test plans and validation tasks due in the next 14 days">
          <DeadlineList items={data.deadlines} />
        </Panel>
      </div>

      <div className="mt-3 grid gap-3 xl:grid-cols-2">
        <Panel title="Planned vs Unplanned Work" info="Hours logged per day, last 7 days" actions={<WorkloadLegend data={data.workload} />}>
          <WorkloadChart data={data.workload} />
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatTile label="Overdue Items" value={overview.overdue} tone="danger" />
            <StatTile label="Blocked Tasks" value={overview.blockedTasks} tone="major" />
            <StatTile label="Runs Passed (7 d)" value={overview.executionsPassed} tone="success" />
            <StatTile label="Runs Failed (7 d)" value={overview.executionsFailed} tone="danger" />
          </div>
        </Panel>
        <Panel title="Recent Activity" bodyClassName="max-h-[420px] overflow-y-auto">
          <ActivityFeed items={data.recentActivity} />
        </Panel>
      </div>

      <Panel title="Quick Tools" className="mt-3">
        <QuickTools tools={data.quickTools} />
      </Panel>
    </>
  )
}
