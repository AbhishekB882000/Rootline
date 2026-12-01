import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ChargerConfig, Severity } from '@/types'
import { productionService, type NewProductionCase } from '@/services'
import { FormDialog } from '@/components/ui/FormDialog'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { ChargerConfigFields } from '@/components/records/ChargerConfigFields'
import { EMPTY_CONFIG, isConfigComplete, trimConfig } from '@/components/records/chargerConfig'
import { SEVERITY, optionsFrom } from '@/components/ui/badges'
import { invalidateRecords } from '@/lib/queryKeys'

export function NewProductionCaseDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const create = useMutation({ mutationFn: (input: NewProductionCase) => productionService.create(input), onSuccess: () => invalidateRecords(client) })

  const [title, setTitle] = useState('')
  const [line, setLine] = useState('')
  const [station, setStation] = useState('')
  const [batch, setBatch] = useState('')
  const [config, setConfig] = useState<ChargerConfig>(EMPTY_CONFIG)
  const [severity, setSeverity] = useState<Severity>('major')
  const [failure, setFailure] = useState('')
  const [failed, setFailed] = useState('')
  const [tested, setTested] = useState('')
  const failedN = Number(failed)
  const testedN = Number(tested)
  const countsOk = failed !== '' && tested !== '' && failedN >= 0 && testedN > 0 && failedN <= testedN
  const valid = Boolean(title.trim() && line.trim() && failure.trim() && isConfigComplete(config) && countsOk)

  return (
    <FormDialog
      size="lg"
      title="New Production Case"
      description="A failure seen on the line. Log further failures and corrective action from the case page."
      submitLabel="Create case"
      valid={valid}
      pending={create.isPending}
      error={create.error?.message ?? (failed && tested && !countsOk ? 'Failed units must be between 0 and tested units.' : undefined)}
      onClose={onClose}
      onSubmit={() =>
        create.mutate(
          {
            title: title.trim(),
            line: line.trim(),
            station: station.trim(),
            batch: batch.trim(),
            ...trimConfig(config),
            severity,
            failureDescription: failure.trim(),
            failedUnits: failedN,
            testedUnits: testedN,
            firstSeenAt: new Date().toISOString(),
          },
          {
            onSuccess: (c) => {
              onClose()
              navigate(`/production/${c.id}`)
            },
          },
        )
      }
    >
      <div className="grid gap-3 sm:grid-cols-[1fr_160px]">
        <Field label="Title" required>
          {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. HiPot leakage fail at EOL" />}
        </Field>
        <Field label="Severity">
          {(id) => <SelectInput id={id} options={optionsFrom(SEVERITY)} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} />}
        </Field>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Line" required>
          {(id) => <TextInput id={id} value={line} onChange={(e) => setLine(e.target.value)} />}
        </Field>
        <Field label="Station">
          {(id) => <TextInput id={id} value={station} onChange={(e) => setStation(e.target.value)} />}
        </Field>
        <Field label="Batch">
          {(id) => <TextInput id={id} value={batch} onChange={(e) => setBatch(e.target.value)} />}
        </Field>
      </div>
      <ChargerConfigFields value={config} onChange={setConfig} />
      <Field label="Failure description" required>
        {(id) => <TextArea id={id} rows={2} value={failure} onChange={(e) => setFailure(e.target.value)} placeholder="What fails, at which test step, with values" />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Failed units" required>
          {(id) => <TextInput id={id} type="number" min="0" value={failed} onChange={(e) => setFailed(e.target.value)} />}
        </Field>
        <Field label="Tested units" required>
          {(id) => <TextInput id={id} type="number" min="1" value={tested} onChange={(e) => setTested(e.target.value)} />}
        </Field>
      </div>
    </FormDialog>
  )
}
