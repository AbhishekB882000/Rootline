import { Link } from 'react-router'
import { ExternalLink } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { Panel } from '@/components/ui/Panel'
import { Fact } from '@/components/ui/Fact'
import { CopyText } from '@/components/ui/CopyText'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { TOOL_INTEGRATION } from '@/components/ui/badges'
import { getModule } from '@/config/navigation'
import { entityPath } from '@/lib/entities'
import { LaunchToolButton } from '@/features/tools/LaunchToolButton'
import { AgentChip } from '@/features/agent/AgentChip'
import { useTool } from '@/features/tools/hooks'

/** The built-in tool record behind this page (Test_Automation\Energy Meter). */
const ENERGY_METER_TOOL_ID = 'tool-energy-meter'

/**
 * Energy Meter module. The meter is read over RS485 by the Energy Meter tool on this PC (the
 * browser can't open COM ports), so this page launches it and explains it. Its text comes from
 * the tool record, so edits made in Tools & Utilities show here too.
 */
export default function EnergyMeterPage() {
  const module = getModule('energy')
  const { data: tool, isPending, isError } = useTool(ENERGY_METER_TOOL_ID)

  if (isPending) return <DetailSkeleton label="Loading Energy Meter" />
  if (isError || !tool)
    return <RecordNotFound what="Tool" id={ENERGY_METER_TOOL_ID} backTo="/tools" backLabel="Back to Tools & Utilities" />

  const toolPath = entityPath({ type: 'tool', id: tool.id })
  return (
    <>
      <PageHeader
        title={module.label}
        meta={module.description}
        actions={
          <>
            <Link
              to={toolPath}
              className="flex items-center gap-1 text-2xs font-medium text-accent-strong hover:underline"
            >
              <ExternalLink className="size-3.5" aria-hidden />
              Tool record
            </Link>
            <LaunchToolButton tool={tool} />
          </>
        }
      />
      <AgentChip />
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="What It Does">
            <p className="text-xs text-fg">{tool.purpose}</p>
          </Panel>
          <Panel title="How to Use" info="Launch opens the Energy Meter window on this PC">
            {tool.usage ? (
              <p className="whitespace-pre-line text-xs leading-relaxed text-fg">{tool.usage}</p>
            ) : (
              <p className="text-xs text-fg-subtle">No usage notes.</p>
            )}
          </Panel>
        </div>
        <aside className="space-y-3">
          <Panel title="Details">
            <dl className="grid grid-cols-2 gap-3">
              <Fact label="Interface">RS485, Modbus RTU</Fact>
              <Fact label="Integration">
                <SpecBadge spec={TOOL_INTEGRATION[tool.integration]} />
              </Fact>
            </dl>
            <dl className="mt-3 space-y-2">
              {tool.launcher && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Launcher</dt>
                  <dd>
                    <CopyText value={tool.launcher} label="launcher" />
                  </dd>
                </div>
              )}
              {tool.location && (
                <div>
                  <dt className="text-2xs text-fg-subtle">Location</dt>
                  <dd>
                    <CopyText value={tool.location} label="location" />
                  </dd>
                </div>
              )}
            </dl>
          </Panel>
          <Panel title="Adding a Meter Model">
            <p className="text-xs text-fg">
              Each meter model is one JSON register map in the tool folder. See ADDING_A_METER.md there. Only maps
              checked against the manufacturer&apos;s document can be connected.
            </p>
          </Panel>
        </aside>
      </div>
    </>
  )
}
