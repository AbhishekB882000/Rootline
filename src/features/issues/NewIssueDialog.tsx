import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import type { IssueSource, Priority, Severity } from '@/types'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, SelectInput, SuggestInput, TextArea, TextInput } from '@/components/ui/form'
import { ISSUE_SOURCE, PRIORITY, SEVERITY, optionsFrom } from '@/components/ui/badges'
import { CURRENT_USER } from '@/services'
import { useChargerModels, useCreateIssue } from './hooks'

/** Quick issue capture. Only the essentials are required; detail can be added on the issue page. */
export function NewIssueDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const { data: models = [] } = useChargerModels()
  const create = useCreateIssue()

  const [title, setTitle] = useState('')
  const [source, setSource] = useState<IssueSource>('validation')
  const [severity, setSeverity] = useState<Severity>('major')
  const [priority, setPriority] = useState<Priority>('high')
  const [product, setProduct] = useState('')
  const [modelName, setModelName] = useState('')
  const [hwRevision, setHwRevision] = useState('')
  const [firmwareVersion, setFirmwareVersion] = useState('')
  const [description, setDescription] = useState('')
  const [steps, setSteps] = useState('')
  const [expected, setExpected] = useState('')
  const [actual, setActual] = useState('')

  // Known model → suggest its product, HW revisions and firmware; anything new can be typed.
  const known = models.find((m) => m.model === modelName.trim())
  const products = [...new Set(models.map((m) => m.product))]
  const valid = title.trim() && product.trim() && modelName.trim() && hwRevision.trim() && firmwareVersion.trim() && actual.trim()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!valid) return
    create.mutate(
      {
        title: title.trim(),
        description: description.trim(),
        source,
        severity,
        priority,
        product: product.trim(),
        chargerModel: modelName.trim(),
        hwRevision: hwRevision.trim(),
        firmwareVersion: firmwareVersion.trim(),
        reproSteps: steps.split('\n').map((s) => s.trim()).filter(Boolean),
        expected: expected.trim(),
        actual: actual.trim(),
        impact: '',
        owner: CURRENT_USER,
        tags: [],
        links: [],
      },
      {
        onSuccess: (issue) => {
          onClose()
          navigate(`/issues/${issue.id}`)
        },
      },
    )
  }

  return (
    <Modal
      size="lg"
      title="New Issue"
      description="Capture it now so it becomes tracked work — details can follow."
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="new-issue" disabled={!valid || create.isPending}>
            Create issue
          </Button>
        </>
      }
    >
      <form id="new-issue" onSubmit={submit} className="space-y-3">
        <Field label="Title" required>
          {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Short symptom, e.g. RFID not read after OTA" />}
        </Field>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Source">
            {(id) => <SelectInput id={id} options={optionsFrom(ISSUE_SOURCE)} value={source} onChange={(e) => setSource(e.target.value as IssueSource)} />}
          </Field>
          <Field label="Severity">
            {(id) => <SelectInput id={id} options={optionsFrom(SEVERITY)} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} />}
          </Field>
          <Field label="Priority">
            {(id) => <SelectInput id={id} options={optionsFrom(PRIORITY)} value={priority} onChange={(e) => setPriority(e.target.value as Priority)} />}
          </Field>
        </div>
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="Product" required>
            {(id) => <SuggestInput id={id} value={product} onChange={setProduct} suggestions={products} placeholder="e.g. DC fast charger" />}
          </Field>
          <Field label="Charger model" required>
            {(id) => (
              <SuggestInput
                id={id}
                value={modelName}
                suggestions={models.map((m) => m.model)}
                onChange={(v) => {
                  setModelName(v)
                  const match = models.find((m) => m.model === v)
                  if (match && !product) setProduct(match.product)
                }}
              />
            )}
          </Field>
          <Field label="HW revision" required>
            {(id) => <SuggestInput id={id} value={hwRevision} onChange={setHwRevision} suggestions={known?.hwRevisions ?? []} />}
          </Field>
          <Field label="Firmware version" required>
            {(id) => <SuggestInput id={id} value={firmwareVersion} onChange={setFirmwareVersion} suggestions={known?.firmwareVersions ?? []} className="font-mono" />}
          </Field>
        </div>
        <Field label="Description">
          {(id) => <TextArea id={id} rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        <Field label="Repro steps" hint="One step per line.">
          {(id) => <TextArea id={id} rows={3} value={steps} onChange={(e) => setSteps(e.target.value)} />}
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Expected">
            {(id) => <TextArea id={id} rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} />}
          </Field>
          <Field label="Actual" required>
            {(id) => <TextArea id={id} rows={2} value={actual} onChange={(e) => setActual(e.target.value)} />}
          </Field>
        </div>
        {create.isError && <p className="text-2xs text-danger-ink">{create.error.message}</p>}
      </form>
    </Modal>
  )
}
