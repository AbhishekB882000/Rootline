import { useState, type FormEvent } from 'react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Fact } from '@/components/ui/Fact'
import { StatTile } from '@/components/ui/StatTile'
import { SpecBadge } from '@/components/ui/StatusBadge'
import { RecordHeader } from '@/components/records/RecordHeader'
import { DetailSkeleton, RecordNotFound } from '@/components/records/RecordState'
import { StatusChange } from '@/components/records/StatusChange'
import { EditableText } from '@/components/records/EditableText'
import { LinkedRecords } from '@/components/records/LinkedRecords'
import { ActivityTimeline } from '@/components/records/ActivityTimeline'
import { PRODUCTION_STATUS, SEVERITY } from '@/components/ui/badges'
import { PRODUCTION_STATUSES } from '@/services'
import { formatDate, percent } from '@/lib/format'
import type { ProductionCase } from '@/types'
import { useProductionCase, useProductionMutations } from './hooks'
import { RecurrenceChart } from './RecurrenceChart'

function LogFailures({ onLog, pending, error }: { onLog: (failed: number, tested: number) => void; pending: boolean; error?: string }) {
  const [failed, setFailed] = useState('')
  const [tested, setTested] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    onLog(Number(failed), Number(tested))
    setFailed('')
    setTested('')
  }
  const input = 'h-7 w-20 rounded-sm border border-border-strong bg-surface px-2 text-xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring'
  return (
    <form onSubmit={submit} className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3 text-2xs text-fg-muted">
      Log from today's shift:
      <input type="number" min="0" value={failed} onChange={(e) => setFailed(e.target.value)} placeholder="failed" aria-label="Failed units" className={input} />
      of
      <input type="number" min="1" value={tested} onChange={(e) => setTested(e.target.value)} placeholder="tested" aria-label="Tested units" className={input} />
      <Button size="sm" type="submit" disabled={pending || !tested || failed === ''}>
        Log
      </Button>
      {error && <span className="text-danger-ink">{error}</span>}
    </form>
  )
}

function ProductionBody({ c }: { c: ProductionCase }) {
  const m = useProductionMutations(c.id)
  const failRate = c.testedUnits ? c.failedUnits / c.testedUnits : 0
  const thisWeek = c.recurrence.at(-1)?.count ?? 0
  const lastWeek = c.recurrence.at(-2)?.count ?? 0

  return (
    <>
      <RecordHeader
        crumbs={[{ label: 'Production Support', to: '/production' }]}
        recordKey={c.key}
        title={c.title}
        badges={
          <>
            <SpecBadge spec={PRODUCTION_STATUS[c.status]} />
            <SpecBadge spec={SEVERITY[c.severity]} />
            <span className="text-2xs text-fg-muted">
              {c.line} · {c.station}
            </span>
          </>
        }
        actions={
          <StatusChange
            recordKey={c.key}
            current={c.status}
            statuses={PRODUCTION_STATUSES}
            specs={PRODUCTION_STATUS}
            pending={m.setStatus.isPending}
            onChange={(to, note) => m.setStatus.mutateAsync({ to, note })}
          />
        }
      />

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-3">
          <Panel title="Failure Record">
            <p className="text-xs leading-relaxed text-fg">{c.failureDescription}</p>
            <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatTile label="Fail rate" value={percent(failRate)} tone="danger" />
              <StatTile label="Failed units" value={c.failedUnits} tone="neutral" />
              <StatTile label="Tested units" value={c.testedUnits} tone="neutral" />
              <StatTile label="This week (prev)" value={`${thisWeek} (${lastWeek})`} tone={thisWeek > lastWeek ? 'major' : 'success'} />
            </div>
            <dl className="mt-3 grid grid-cols-2 gap-3 rounded-md bg-surface-2 p-2.5 sm:grid-cols-5">
              <Fact label="Model">{c.chargerModel}</Fact>
              <Fact label="HW revision">{c.hwRevision}</Fact>
              <Fact label="Firmware" mono>
                {c.firmwareVersion}
              </Fact>
              <Fact label="Batch">{c.batch}</Fact>
              <Fact label="First seen">{formatDate(c.firstSeenAt)}</Fact>
            </dl>
          </Panel>

          <Panel title="Recurrence" info="Failures per week, from line logs">
            <RecurrenceChart recurrence={c.recurrence} />
            <LogFailures
              pending={m.logFailures.isPending}
              error={m.logFailures.error?.message}
              onLog={(failed, tested) => m.logFailures.mutate({ failed, tested })}
            />
          </Panel>

          <div className="grid gap-3 lg:grid-cols-2">
            <EditableText
              title="Containment"
              info="Immediate action to protect customers (quarantine, extra test, rework)"
              value={c.containment}
              placeholder="No containment recorded."
              onSave={(containment) => m.update.mutateAsync({ containment })}
            />
            <EditableText
              title="Corrective Action"
              info="Permanent fix to the root cause"
              value={c.correctiveAction}
              placeholder="No corrective action yet."
              onSave={(correctiveAction) => m.update.mutateAsync({ correctiveAction })}
            />
          </div>
        </div>

        <aside className="space-y-3">
          <LinkedRecords refs={c.links} owner={{ type: 'production_case', id: c.id }} />
          <ActivityTimeline entity={{ type: 'production_case', id: c.id }} />
        </aside>
      </div>
    </>
  )
}

export function ProductionDetail({ id }: { id: string }) {
  const { data, isPending, isError } = useProductionCase(id)
  if (isPending) return <DetailSkeleton label="Loading production case" />
  if (isError) return <RecordNotFound what="Production case" id={id} backTo="/production" backLabel="Back to Production Support" />
  return <ProductionBody c={data} />
}
