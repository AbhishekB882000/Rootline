import { Link, useNavigate, useParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps, type TooltipValueType } from 'recharts'
import { useState } from 'react'
import { Bot, ClipboardPlus, Eye, EyeOff, Play, Plus, Trash2, Wrench } from 'lucide-react'
import { CopyText } from '@/components/ui/CopyText'
import { OpenToolButton } from '@/components/ui/OpenToolButton'
import { useCreateParam } from '@/lib/useCreateParam'
import { LogRunDialog, NewScriptDialog } from './AutomationForms'
import { LaunchToolButton } from '@/features/tools/LaunchToolButton'
import { AgentChip } from '@/features/agent/AgentChip'
import { RecentSessions } from '@/features/agent/RecentSessions'
import { useRemovedBuiltIns, useRemoveTool, useRestoreBuiltIns, useSetToolHidden } from '@/features/tools/hooks'
import type { AutomationScript, Tool } from '@/types'
import { automationService, isBuiltInTool, linksService, toolsService } from '@/services'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Fact } from '@/components/ui/Fact'
import { StatTile } from '@/components/ui/StatTile'
import { SearchInput } from '@/components/ui/SearchInput'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { RecordHeader } from '@/components/records/RecordHeader'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { AUTOMATION_RESULT, TOOL_INTEGRATION } from '@/components/ui/badges'
import { formatDate, formatDateTime, percent, relativeTime } from '@/lib/format'
import { useUrlParams } from '@/lib/useUrlParams'
import { cn } from '@/lib/cn'

const duration = (sec: number) => `${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, '0')}s`

/** Pass/fail per run: these are result states, so they use the status tones with a text legend. */
const SERIES = [
  { key: 'passed', label: 'Scenarios passed', color: 'var(--success)' },
  { key: 'failed', label: 'Scenarios failed', color: 'var(--danger)' },
] as const

function RunTooltip({ active, payload, label }: TooltipContentProps<TooltipValueType, string | number>) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-md border border-border bg-surface px-2.5 py-2 text-2xs shadow-pop">
      <p className="mb-1 font-semibold text-fg">{label}</p>
      {SERIES.map((s) => (
        <p key={s.key} className="flex items-center gap-1.5 text-fg-muted">
          <span className="size-2 rounded-sm" style={{ background: s.color }} aria-hidden />
          {s.label}
          <span className="ml-auto pl-3 font-semibold tabular-nums text-fg">{Number(payload.find((p) => p.dataKey === s.key)?.value ?? 0)}</span>
        </p>
      ))}
    </div>
  )
}

function RunChart({ script }: { script: AutomationScript }) {
  const rows = script.runs.map((r) => ({ run: `${formatDate(r.startedAt)} · ${r.firmwareVersion}`, passed: r.passed, failed: r.failed }))
  return (
    <>
      <div className="mb-2 flex gap-3 text-2xs text-fg-muted">
        {SERIES.map((s) => (
          <span key={s.key} className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm" style={{ background: s.color }} aria-hidden />
            {s.label}
          </span>
        ))}
      </div>
      <div className="h-44" aria-hidden>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: -22 }} barCategoryGap="30%">
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            <XAxis dataKey="run" tickLine={false} axisLine={{ stroke: 'var(--border-strong)' }} tick={{ fill: 'var(--fg-muted)', fontSize: 10 }} />
            <YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--fg-subtle)', fontSize: 11 }} allowDecimals={false} />
            <Tooltip content={RunTooltip} cursor={{ fill: 'var(--surface-2)' }} />
            <Bar dataKey="passed" stackId="r" fill={SERIES[0].color} stroke="var(--surface)" strokeWidth={2} maxBarSize={36} isAnimationActive={false} />
            <Bar dataKey="failed" stackId="r" fill={SERIES[1].color} stroke="var(--surface)" strokeWidth={2} maxBarSize={36} radius={[4, 4, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <table className="sr-only">
        <caption>Scenarios passed and failed per run</caption>
        <tbody>
          {rows.map((r) => (
            <tr key={r.run}>
              <td>{r.run}</td>
              <td>{r.passed} passed</td>
              <td>{r.failed} failed</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

/** Hide / show and delete on a testing tool card. */
function ToolCardActions({ tool }: { tool: Tool }) {
  const setHidden = useSetToolHidden()
  const remove = useRemoveTool()
  const busy = setHidden.isPending || remove.isPending
  const onDelete = () => {
    const note = isBuiltInTool(tool.id) ? ' Its folder on disk is not touched, and it can be brought back with "Restore deleted built-in tools".' : ''
    if (window.confirm(`Delete ${tool.name} from the portal?${note} Hide keeps it instead.`)) remove.mutate(tool.id)
  }
  return (
    <span className="ml-auto flex items-center gap-1">
      <Button
        size="sm"
        variant="ghost"
        disabled={busy}
        onClick={() => setHidden.mutate({ id: tool.id, hidden: !tool.hidden })}
        title={tool.hidden ? `Show ${tool.name} again` : `Hide ${tool.name} from Test Automation and Quick Tools`}
      >
        {tool.hidden ? <Eye className="size-3.5" aria-hidden /> : <EyeOff className="size-3.5" aria-hidden />}
        {tool.hidden ? 'Show' : 'Hide'}
      </Button>
      <Button size="sm" variant="ghost" disabled={busy} onClick={onDelete} title={`Delete ${tool.name}`} className="hover:text-danger-ink">
        <Trash2 className="size-3.5" aria-hidden />
        Delete
      </Button>
    </span>
  )
}

/** Test automation tools (apps/dashboards that run tests), as opposed to individual scripts below. */
function TestingTools() {
  const { data: all = [] } = useQuery({ queryKey: ['tools', 'list', { category: 'test_automation' }], queryFn: () => toolsService.list({ category: 'test_automation' }) })
  const { data: removed = [] } = useRemovedBuiltIns()
  const restore = useRestoreBuiltIns()
  const [showHidden, setShowHidden] = useState(false)
  const hiddenCount = all.filter((t) => t.hidden).length
  const tools = showHidden ? all : all.filter((t) => !t.hidden)
  return (
    <Panel
      title="Testing Tools"
      info="Automation apps and dashboards. Launch starts an integrated tool on this PC. Hide keeps a tool but takes it off this list and Quick Tools; Delete removes it from the portal."
      className="mb-3"
      actions={
        <span className="flex items-center gap-3">
          {hiddenCount > 0 && (
            <button type="button" onClick={() => setShowHidden((v) => !v)} className="text-2xs font-medium text-accent-strong hover:underline" aria-pressed={showHidden}>
              {showHidden ? 'Hide hidden tools' : `Show hidden (${hiddenCount})`}
            </button>
          )}
          {removed.length > 0 && (
            <button
              type="button"
              disabled={restore.isPending}
              onClick={() => restore.mutate()}
              title={removed.join(', ')}
              className="text-2xs font-medium text-accent-strong hover:underline disabled:opacity-50"
            >
              Restore deleted built-in tools ({removed.length})
            </button>
          )}
          <Link to="/tools?new=1" className="text-2xs font-medium text-accent-strong hover:underline">
            Add testing tool
          </Link>
        </span>
      }
    >
      {tools.length === 0 ? (
        <EmptyState
          message={hiddenCount ? `All testing tools are hidden. Use Show hidden (${hiddenCount}).` : 'No testing tools yet. Add one in Tools & Utilities with category Test automation.'}
          icon={Wrench}
        />
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {tools.map((t) => (
            <div key={t.id} className={cn('flex flex-col rounded-md border border-border p-3', t.hidden && 'border-dashed bg-surface-2 opacity-75')}>
              <div className="flex items-start justify-between gap-2">
                <Link to={`/tools/${t.id}`} className="flex items-center gap-2 hover:text-accent-strong">
                  <span className="flex size-8 items-center justify-center rounded-md bg-accent-soft text-accent-strong">
                    <Bot className="size-4" aria-hidden />
                  </span>
                  <span className="text-sm font-semibold text-fg hover:text-accent-strong">{t.name}</span>
                </Link>
                <span className="flex items-center gap-1.5">
                  {t.hidden && <span className="text-2xs font-medium text-fg-subtle">Hidden</span>}
                  <SpecBadge spec={TOOL_INTEGRATION[t.integration]} />
                </span>
              </div>
              <p className="mt-2 line-clamp-2 text-xs text-fg-muted">{t.purpose}</p>
              {t.launcher && (
                <div className="mt-2">
                  <p className="text-2xs text-fg-subtle">Launcher</p>
                  <CopyText value={t.launcher} label="launcher path" />
                </div>
              )}
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <LaunchToolButton tool={t} />
                {t.url && <OpenToolButton url={t.url} />}
                <Link to={`/tools/${t.id}`} className="text-2xs font-medium text-accent-strong hover:underline">
                  Usage & details
                </Link>
                <ToolCardActions tool={t} />
              </div>
            </div>
          ))}
        </div>
      )}
    </Panel>
  )
}

function AutomationList({ onCreate }: { onCreate: () => void }) {
  const navigate = useNavigate()
  const { get, set } = useUrlParams()
  const search = get('q')
  const { data: rows, isPending } = useQuery({ queryKey: ['automation', 'list', search], queryFn: () => automationService.list(search || undefined) })
  const { data: s } = useQuery({ queryKey: ['automation', 'summary'], queryFn: () => automationService.summary() })

  return (
    <>
      <PageHeader
        title="Test Automation"
        meta="Scripts, the test cases they cover and their run history"
        actions={
          <Button variant="primary" size="sm" onClick={onCreate}>
            <Plus className="size-3.5" aria-hidden />
            New Script
          </Button>
        }
      />
      {s && (
        <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <StatTile label="Failing scripts (latest run)" value={s.failingScripts} tone={s.failingScripts ? 'danger' : 'success'} className="bg-surface" />
          <StatTile label={`Cases automated (${s.automatedCases}/${s.totalCases})`} value={s.totalCases ? percent(s.automatedCases / s.totalCases) : '—'} tone="accent" className="bg-surface" />
          <StatTile label="Runs, last 7 days" value={s.runsLast7d} tone="neutral" className="bg-surface" />
          <StatTile label="Scripts" value={s.scripts} tone="neutral" className="bg-surface" />
        </div>
      )}
      <AgentChip />
      <div className="mb-3">
        <RecentSessions />
      </div>
      <TestingTools />
      <Panel title="Scripts" bodyClassName="p-0">
        <div className="px-3 pt-3">
          <SearchInput value={search} onChange={(q) => set({ q })} placeholder="Search scripts, frameworks, scenarios…" className="w-full sm:w-72" />
        </div>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[860px] text-left text-xs">
            <thead>
              <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
                <th className="w-20 py-2 pl-3 font-medium">Key</th>
                <th className="py-2 font-medium">Script</th>
                <th className="w-36 py-2 font-medium">Framework</th>
                <th className="w-20 py-2 font-medium">Cases</th>
                <th className="w-28 py-2 font-medium">Recent runs</th>
                <th className="w-24 py-2 font-medium">Latest</th>
                <th className="w-24 py-2 pr-3 text-right font-medium">Last run</th>
              </tr>
            </thead>
            <tbody>
              {isPending && (
                <tr>
                  <td colSpan={7} className="p-3">
                    <div className="h-16 animate-pulse rounded bg-surface-2" />
                  </td>
                </tr>
              )}
              {rows?.map(({ script, stability }) => {
                const last = script.runs.at(-1)
                return (
                  <tr key={script.id} onClick={() => navigate(`/automation/${script.id}`)} className="cursor-pointer border-b border-border hover:bg-surface-2">
                    <td className="py-2 pl-3 font-mono text-2xs font-semibold">
                      <Link to={`/automation/${script.id}`} onClick={(ev) => ev.stopPropagation()} className="text-accent-strong hover:underline">
                        {script.key}
                      </Link>
                    </td>
                    <td className="py-2 pr-2">
                      <span className="font-medium text-fg">{script.name}</span>
                      <span className="block truncate text-2xs text-fg-subtle">{script.description}</span>
                    </td>
                    <td className="py-2 text-2xs text-fg-muted">{script.framework}</td>
                    <td className="py-2 text-2xs text-fg">{script.caseIds.length}</td>
                    <td className="py-2">
                      <span className="flex items-center gap-1" title={`${percent(stability)} of recent runs passed`}>
                        {script.runs.slice(-8).map((r) => (
                          <span key={r.id} className={cn('size-2.5 rounded-sm', r.result === 'pass' ? 'bg-success' : r.result === 'fail' ? 'bg-danger' : 'bg-major')} aria-hidden />
                        ))}
                        <span className="ml-1 text-2xs text-fg-muted">{percent(stability)}</span>
                      </span>
                    </td>
                    <td className="py-2">{last ? <SpecBadge spec={AUTOMATION_RESULT[last.result]} /> : <span className="text-fg-subtle">—</span>}</td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right text-2xs text-fg-subtle">{last ? relativeTime(last.startedAt) : 'Never'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {rows?.length === 0 && (
            <div className="py-6">
              <EmptyState message={search ? 'No scripts match.' : 'No scripts yet. Register one with New Script.'} icon={Bot} />
            </div>
          )}
        </div>
      </Panel>
    </>
  )
}

function AutomationDetail({ id }: { id: string }) {
  const { data: script, isPending, isError } = useQuery({ queryKey: ['automation', 'script', id], queryFn: () => automationService.get(id) })
  const [logging, setLogging] = useState(false)
  // Covered cases: chosen at registration plus any test case linked later.
  const caseIds = [...new Set([...(script?.caseIds ?? []), ...(script?.links ?? []).filter((l) => l.type === 'test_case').map((l) => l.id)])]
  const caseRefs = caseIds.map((cid) => ({ type: 'test_case' as const, id: cid }))
  const { data: cases = [] } = useQuery({ queryKey: ['links', caseRefs], queryFn: () => linksService.resolve(caseRefs), enabled: caseRefs.length > 0 })
  if (isPending) return <DetailSkeleton label="Loading script" />
  if (isError) return <RecordNotFound what="Automation script" id={id} backTo="/automation" backLabel="Back to Test Automation" />
  const last = script.runs.at(-1)
  const runs = [...script.runs].reverse()

  return (
    <>
      <RecordHeader
        crumbs={[{ label: 'Test Automation', to: '/automation' }]}
        recordKey={script.key}
        title={script.name}
        badges={
          <>
            {last && <SpecBadge spec={AUTOMATION_RESULT[last.result]} />}
            <span className="text-2xs text-fg-muted">{script.framework}</span>
          </>
        }
        actions={
          <>
            <Button size="sm" variant="primary" onClick={() => setLogging(true)}>
              <ClipboardPlus className="size-3.5" aria-hidden />
              Log run
            </Button>
            <Button size="sm" disabled title="Running scripts from the portal arrives with test execution integration">
              <Play className="size-3.5" aria-hidden />
              Run now
            </Button>
          </>
        }
      />
      {logging && <LogRunDialog scriptId={script.id} onClose={() => setLogging(false)} />}
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Overview">
            <p className="text-xs text-fg">{script.description}</p>
            <dl className="mt-3 grid grid-cols-2 gap-3 rounded-md bg-surface-2 p-2.5 sm:grid-cols-3">
              <Fact label="Repository path" mono>
                {script.repoPath}
              </Fact>
              <Fact label="Framework">{script.framework}</Fact>
              <Fact label="Runs">{script.runs.length}</Fact>
            </dl>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <div>
                <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">Scenarios</h3>
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-fg">
                  {script.scenarios.map((sc) => (
                    <li key={sc}>{sc}</li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">Covers test cases</h3>
                <ul className="space-y-0.5 text-xs">
                  {cases.map((c) => (
                    <li key={c.ref.id}>
                      <Link to={c.path} className="font-mono text-2xs font-semibold text-accent-strong hover:underline">
                        {c.key}
                      </Link>{' '}
                      <span className="text-fg">{c.title}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </Panel>

          <Panel title="Run History" info="Scenarios passed and failed per run">
            {script.runs.length ? <RunChart script={script} /> : <EmptyState message="Never run." icon={Bot} />}
          </Panel>

          <Panel title="Runs" bodyClassName="p-0">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[600px] text-left text-xs">
                <thead>
                  <tr className="border-y border-border bg-surface-2 text-xs text-fg-muted">
                    <th className="py-1.5 pl-3 font-medium">Started</th>
                    <th className="py-1.5 font-medium">Firmware</th>
                    <th className="py-1.5 font-medium">Result</th>
                    <th className="py-1.5 font-medium">Passed / failed</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id} className="border-b border-border last:border-b-0">
                      <td className="py-2 pl-3 text-2xs text-fg">{formatDateTime(r.startedAt)}</td>
                      <td className="py-2 font-mono text-2xs text-fg">{r.firmwareVersion}</td>
                      <td className="py-2">
                        <SpecBadge spec={AUTOMATION_RESULT[r.result]} />
                      </td>
                      <td className="py-2 text-2xs tabular-nums text-fg-muted">
                        {r.passed} / <span className={r.failed ? 'font-semibold text-danger-ink' : ''}>{r.failed}</span>
                      </td>
                      <td className="py-2 pr-3 text-right text-2xs tabular-nums text-fg-muted">{duration(r.durationSec)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
        <aside className="space-y-3">
          <LinkedRecords refs={script.links} owner={{ type: 'automation_script', id: script.id }} />
          <ActivityTimeline entity={{ type: 'automation_script', id: script.id }} />
        </aside>
      </div>
    </>
  )
}

export default function AutomationPage() {
  const { id } = useParams()
  const [creating, setCreating] = useCreateParam()
  return (
    <>
      {id ? <AutomationDetail key={id} id={id} /> : <AutomationList onCreate={() => setCreating(true)} />}
      {creating && <NewScriptDialog onClose={() => setCreating(false)} />}
    </>
  )
}
