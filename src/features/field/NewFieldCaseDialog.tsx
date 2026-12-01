import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ChargerConfig, Severity } from '@/types'
import { fieldService, type NewFieldCase } from '@/services'
import { FormDialog } from '@/components/ui/FormDialog'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { ChargerConfigFields } from '@/components/records/ChargerConfigFields'
import { EMPTY_CONFIG, isConfigComplete, trimConfig } from '@/components/records/chargerConfig'
import { SEVERITY, optionsFrom } from '@/components/ui/badges'
import { invalidateRecords } from '@/lib/queryKeys'
import { csv, lines } from '@/lib/text'

export function NewFieldCaseDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const create = useMutation({ mutationFn: (input: NewFieldCase) => fieldService.create(input), onSuccess: () => invalidateRecords(client) })

  const [title, setTitle] = useState('')
  const [site, setSite] = useState('')
  const [location, setLocation] = useState('')
  const [customer, setCustomer] = useState('')
  const [serial, setSerial] = useState('')
  const [config, setConfig] = useState<ChargerConfig>(EMPTY_CONFIG)
  const [severity, setSeverity] = useState<Severity>('major')
  const [conditions, setConditions] = useState('')
  const [observations, setObservations] = useState('')
  const [logs, setLogs] = useState('')
  const valid = Boolean(title.trim() && site.trim() && isConfigComplete(config))

  return (
    <FormDialog
      size="lg"
      title="New Field Case"
      description="A site investigation. Raise or link the underlying bug from the case page."
      submitLabel="Create case"
      valid={valid}
      pending={create.isPending}
      error={create.error?.message}
      onClose={onClose}
      onSubmit={() =>
        create.mutate(
          {
            title: title.trim(),
            site: site.trim(),
            location: location.trim(),
            customer: customer.trim(),
            chargerSerial: serial.trim(),
            ...trimConfig(config),
            severity,
            fieldConditions: csv(conditions),
            observations: lines(observations),
            logsCollected: lines(logs),
            reportedAt: new Date().toISOString(),
          },
          {
            onSuccess: (c) => {
              onClose()
              navigate(`/field/${c.id}`)
            },
          },
        )
      }
    >
      <div className="grid gap-3 sm:grid-cols-[1fr_160px]">
        <Field label="Title" required>
          {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Symptom as reported" />}
        </Field>
        <Field label="Severity">
          {(id) => <SelectInput id={id} options={optionsFrom(SEVERITY)} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} />}
        </Field>
      </div>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Site" required>
          {(id) => <TextInput id={id} value={site} onChange={(e) => setSite(e.target.value)} />}
        </Field>
        <Field label="Location">
          {(id) => <TextInput id={id} value={location} onChange={(e) => setLocation(e.target.value)} placeholder="City, state" />}
        </Field>
        <Field label="Customer">
          {(id) => <TextInput id={id} value={customer} onChange={(e) => setCustomer(e.target.value)} />}
        </Field>
        <Field label="Charger serial">
          {(id) => <TextInput id={id} value={serial} onChange={(e) => setSerial(e.target.value)} className="font-mono" />}
        </Field>
      </div>
      <ChargerConfigFields value={config} onChange={setConfig} />
      <Field label="Field conditions" hint="Comma separated, e.g. Ambient 41 °C, Grid 400 V ±5%, 4G −95 dBm">
        {(id) => <TextInput id={id} value={conditions} onChange={(e) => setConditions(e.target.value)} />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Observations" hint="One per line">
          {(id) => <TextArea id={id} rows={3} value={observations} onChange={(e) => setObservations(e.target.value)} />}
        </Field>
        <Field label="Logs collected" hint="One per line">
          {(id) => <TextArea id={id} rows={3} value={logs} onChange={(e) => setLogs(e.target.value)} />}
        </Field>
      </div>
    </FormDialog>
  )
}
