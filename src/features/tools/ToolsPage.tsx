import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { FilterX, Pencil, Plus, Star, Wrench } from 'lucide-react'
import { CopyText } from '@/components/ui/CopyText'
import { OpenToolButton } from '@/components/ui/OpenToolButton'
import { useCreateParam } from '@/lib/useCreateParam'
import { ToolFormDialog } from './ToolFormDialog'
import { LaunchToolButton } from './LaunchToolButton'
import { AgentChip } from '@/features/agent/AgentChip'
import type { Tool, ToolCategory, ToolIntegration } from '@/types'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Fact } from '@/components/ui/Fact'
import { SearchInput } from '@/components/ui/SearchInput'
import { FilterSelect } from '@/components/ui/FilterSelect'
import { EmptyState } from '@/components/ui/EmptyState'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { RecordHeader } from '@/components/records/RecordHeader'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { TOOL_CATEGORY, TOOL_INTEGRATION, optionsFrom } from '@/components/ui/badges'
import { useUrlParams } from '@/lib/useUrlParams'
import { cn } from '@/lib/cn'
import { useTool, useTools, useToggleQuickAccess } from './hooks'
import { useAgentTools } from '@/features/agent/hooks'
import { agentToolFor } from '@/services/toolsService'

function PinButton({ tool }: { tool: Tool }) {
  const toggle = useToggleQuickAccess()
  const label = tool.quickAccess ? `Unpin ${tool.name} from Quick Tools` : `Pin ${tool.name} to Quick Tools`
  return (
    <button
      type="button"
      onClick={(e) => {
        e.preventDefault()
        toggle.mutate(tool.id)
      }}
      disabled={toggle.isPending}
      title={label}
      aria-label={label}
      aria-pressed={tool.quickAccess}
      className="rounded p-1 hover:bg-surface-2"
    >
      <Star className={cn('size-4', tool.quickAccess ? 'fill-warning text-warning-ink' : 'text-fg-subtle')} />
    </button>
  )
}


function ToolList({ onCreate }: { onCreate: () => void }) {
  const { get, set, clear } = useUrlParams()
  const search = get('q')
  const category = get('category') as ToolCategory | ''
  const integration = get('integration') as ToolIntegration | ''
  const { data, isPending } = useTools({ search: search || undefined, category: category || undefined, integration: integration || undefined })

  return (
    <>
      <PageHeader
        title="Tools & Utilities"
        meta="Where each tool lives and how to use it. Starred tools show under Quick Tools on the dashboard."
        actions={
          <Button variant="primary" size="sm" onClick={onCreate}>
            <Plus className="size-3.5" aria-hidden />
            New Tool
          </Button>
        }
      />
      <AgentChip />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchInput value={search} onChange={(q) => set({ q })} placeholder="Search tools, purpose, usage…" className="w-full sm:w-72" />
        <FilterSelect aria-label="Category" placeholder="All categories" options={optionsFrom(TOOL_CATEGORY)} value={category} onChange={(e) => set({ category: e.target.value })} className="w-40" />
        <FilterSelect aria-label="Integration" placeholder="Documented + integrated" options={optionsFrom(TOOL_INTEGRATION)} value={integration} onChange={(e) => set({ integration: e.target.value })} className="w-48" />
        {(search || category || integration) && (
          <button type="button" onClick={() => clear()} className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline">
            <FilterX className="size-3.5" aria-hidden />
            Clear
          </button>
        )}
      </div>
      {isPending && <div className="h-40 animate-pulse rounded-md bg-surface-2" />}
      {data?.length === 0 && (
        <Panel>
          <EmptyState message={search || category || integration ? 'No tools match.' : 'No tools yet. Add the ones you use with New Tool.'} icon={Wrench} />
        </Panel>
      )}
      <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
        {data?.map((t) => (
          <Link key={t.id} to={`/tools/${t.id}`} className="flex flex-col rounded-md border border-border bg-surface p-3 shadow-card transition-colors hover:border-accent">
            <div className="flex items-start justify-between gap-2">
              <span className="flex items-center gap-2">
                <span className="flex size-8 items-center justify-center rounded-md bg-accent-soft text-accent-strong">
                  <Wrench className="size-4" aria-hidden />
                </span>
                <span className="text-sm font-semibold text-fg">{t.name}</span>
              </span>
              <PinButton tool={t} />
            </div>
            <p className="mt-2 flex-1 text-xs text-fg-muted">{t.purpose}</p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <SpecBadge spec={TOOL_CATEGORY[t.category]} />
              <SpecBadge spec={TOOL_INTEGRATION[t.integration]} />
              {t.hidden && <span className="text-2xs font-medium text-fg-subtle" title="Hidden from Test Automation and Quick Tools">Hidden</span>}
              <span className="ml-auto truncate font-mono text-2xs text-fg-subtle">{t.location}</span>
            </div>
          </Link>
        ))}
      </div>
    </>
  )
}

function ToolDetail({ id }: { id: string }) {
  const { data: t, isPending, isError } = useTool(id)
  const [editing, setEditing] = useState(false)
  const { data: agentTools } = useAgentTools()
  if (isPending) return <DetailSkeleton label="Loading tool" />
  if (isError) return <RecordNotFound what="Tool" id={id} backTo="/tools" backLabel="Back to Tools & Utilities" />
  // A tool in tools.json: its address comes from config.json ports and its files from the data folder (B9-002).
  const shipped = agentToolFor(t, agentTools)
  return (
    <>
      <AgentChip />
      <RecordHeader
        crumbs={[t.category === 'test_automation' ? { label: 'Test Automation', to: '/automation' } : { label: 'Tools & Utilities', to: '/tools' }]}
        title={t.name}
        badges={
          <>
            <SpecBadge spec={TOOL_CATEGORY[t.category]} />
            <SpecBadge spec={TOOL_INTEGRATION[t.integration]} />
          </>
        }
        actions={
          <>
            <PinButton tool={t} />
            <Button size="sm" onClick={() => setEditing(true)}>
              <Pencil className="size-3.5" aria-hidden />
              Edit
            </Button>
            <LaunchToolButton tool={t} />
            {t.url && <OpenToolButton url={t.url} />}
          </>
        }
      />
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Purpose">
            <p className="text-xs text-fg">{t.purpose}</p>
          </Panel>
          <Panel title="How to Start" info="Where it lives and how to open it">
            <dl className="space-y-2">
              {t.launcher && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Launcher (Launch starts it on this PC through the Rootline agent)</dt>
                  <dd>
                    <CopyText value={t.launcher} label="launcher path" />
                  </dd>
                </div>
              )}
              {shipped?.webUrl && !t.url && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Web UI (while running, port from this PC's Rootline settings)</dt>
                  <dd>
                    <CopyText value={shipped.webUrl} label="address" />
                  </dd>
                </div>
              )}
              {shipped && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Logs, reports and sessions</dt>
                  <dd className="text-xs text-fg">In your Rootline data folder → {shipped.code}</dd>
                </div>
              )}
              {t.url && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Web UI (while running)</dt>
                  <dd>
                    <CopyText value={t.url} label="address" />
                  </dd>
                </div>
              )}
              {t.location && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Location</dt>
                  <dd>
                    <CopyText value={t.location} label="location" />
                  </dd>
                </div>
              )}
            </dl>
          </Panel>
          <Panel title="Usage">
            {t.usage ? <p className="whitespace-pre-line text-xs leading-relaxed text-fg">{t.usage}</p> : <p className="text-xs text-fg-subtle">No usage notes.</p>}
          </Panel>
        </div>
        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3">
              <Fact label="Category">{TOOL_CATEGORY[t.category].label}</Fact>
              <Fact label="Integration">{TOOL_INTEGRATION[t.integration].label}</Fact>
              <Fact label="Quick Tools">{t.quickAccess ? 'Pinned' : 'Not pinned'}</Fact>
            </dl>
          </Panel>
          <LinkedRecords refs={t.links} owner={{ type: 'tool', id: t.id }} />
          <ActivityTimeline entity={{ type: 'tool', id: t.id }} />
        </aside>
      </div>
      {editing && <ToolFormDialog tool={t} onClose={() => setEditing(false)} />}
    </>
  )
}

export default function ToolsPage() {
  const { id } = useParams()
  const [creating, setCreating] = useCreateParam()
  return (
    <>
      {id ? <ToolDetail key={id} id={id} /> : <ToolList onCreate={() => setCreating(true)} />}
      {creating && <ToolFormDialog onClose={() => setCreating(false)} />}
    </>
  )
}
