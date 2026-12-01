import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { AutomationRun, AutomationRunResult } from '@/types'
import { automationService, validationService, type NewAutomationScript } from '@/services'
import { FormDialog } from '@/components/ui/FormDialog'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { AUTOMATION_RESULT, optionsFrom } from '@/components/ui/badges'
import { invalidateRecords } from '@/lib/queryKeys'
import { lines } from '@/lib/text'

/** Registers a script and marks the test cases it covers as automated. */
export function NewScriptDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const { data: cases = [] } = useQuery({ queryKey: ['validation', 'all-cases'], queryFn: () => validationService.listCases() })
  const create = useMutation({ mutationFn: (input: NewAutomationScript) => automationService.create(input), onSuccess: () => invalidateRecords(client) })

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [framework, setFramework] = useState('')
  const [repoPath, setRepoPath] = useState('')
  const [scenarios, setScenarios] = useState('')
  const [caseIds, setCaseIds] = useState<string[]>([])

  return (
    <FormDialog
      size="lg"
      title="New Automation Script"
      submitLabel="Register script"
      valid={Boolean(name.trim())}
      pending={create.isPending}
      error={create.error?.message}
      onClose={onClose}
      onSubmit={() =>
        create.mutate(
          { name: name.trim(), description: description.trim(), framework: framework.trim(), repoPath: repoPath.trim(), scenarios: lines(scenarios), caseIds },
          {
            onSuccess: (s) => {
              onClose()
              navigate(`/automation/${s.id}`)
            },
          },
        )
      }
    >
      <Field label="Name" required>
        {(id) => <TextInput id={id} autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. OCPP 1.6J regression" />}
      </Field>
      <Field label="Description">
        {(id) => <TextInput id={id} value={description} onChange={(e) => setDescription(e.target.value)} />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Framework">
          {(id) => <TextInput id={id} value={framework} onChange={(e) => setFramework(e.target.value)} placeholder="e.g. pytest" />}
        </Field>
        <Field label="Repository path">
          {(id) => <TextInput id={id} value={repoPath} onChange={(e) => setRepoPath(e.target.value)} className="font-mono" />}
        </Field>
      </div>
      <Field label="Scenarios" hint="One per line">
        {(id) => <TextArea id={id} rows={3} value={scenarios} onChange={(e) => setScenarios(e.target.value)} />}
      </Field>
      <div className="flex flex-col gap-1">
        <span className="text-2xs font-medium text-fg-muted">Covers test cases</span>
        {cases.length ? (
          <MultiSelect label="Test cases" options={cases.map((c) => ({ value: c.id, label: `${c.key} · ${c.title}` }))} value={caseIds} onChange={setCaseIds} />
        ) : (
          <p className="text-2xs text-fg-subtle">No test cases yet; link them later from the script page.</p>
        )}
      </div>
    </FormDialog>
  )
}

const pad = (n: number) => String(n).padStart(2, '0')
const localNow = () => {
  const d = new Date()
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** Records a run done outside the portal (CI, bench PC). */
export function LogRunDialog({ scriptId, onClose }: { scriptId: string; onClose: () => void }) {
  const client = useQueryClient()
  const log = useMutation({ mutationFn: (run: Omit<AutomationRun, 'id'>) => automationService.logRun(scriptId, run), onSuccess: () => invalidateRecords(client) })
  const [startedAt, setStartedAt] = useState(localNow())
  const [firmwareVersion, setFirmwareVersion] = useState('')
  const [result, setResult] = useState<AutomationRunResult>('pass')
  const [passed, setPassed] = useState('')
  const [failed, setFailed] = useState('0')
  const [minutes, setMinutes] = useState('')
  const [notes, setNotes] = useState('')
  const valid = Boolean(startedAt && firmwareVersion.trim() && passed !== '' && Number(passed) >= 0 && Number(failed) >= 0)

  return (
    <FormDialog
      title="Log a run"
      description="Record a run done outside the portal so history and stability stay complete."
      submitLabel="Log run"
      valid={valid}
      pending={log.isPending}
      error={log.error?.message}
      onClose={onClose}
      onSubmit={() =>
        log.mutate(
          {
            startedAt: new Date(startedAt).toISOString(),
            firmwareVersion: firmwareVersion.trim(),
            result,
            passed: Number(passed),
            failed: Number(failed) || 0,
            durationSec: Math.round((Number(minutes) || 0) * 60),
            notes: notes.trim() || undefined,
          },
          { onSuccess: onClose },
        )
      }
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Started" required>
          {(id) => <TextInput id={id} type="datetime-local" value={startedAt} onChange={(e) => setStartedAt(e.target.value)} />}
        </Field>
        <Field label="Firmware" required>
          {(id) => <TextInput id={id} autoFocus value={firmwareVersion} onChange={(e) => setFirmwareVersion(e.target.value)} className="font-mono" />}
        </Field>
        <Field label="Result">
          {(id) => <SelectInput id={id} options={optionsFrom(AUTOMATION_RESULT)} value={result} onChange={(e) => setResult(e.target.value as AutomationRunResult)} />}
        </Field>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Scenarios passed" required>
          {(id) => <TextInput id={id} type="number" min="0" value={passed} onChange={(e) => setPassed(e.target.value)} />}
        </Field>
        <Field label="Scenarios failed">
          {(id) => <TextInput id={id} type="number" min="0" value={failed} onChange={(e) => setFailed(e.target.value)} />}
        </Field>
        <Field label="Duration (min)">
          {(id) => <TextInput id={id} type="number" min="0" step="0.5" value={minutes} onChange={(e) => setMinutes(e.target.value)} />}
        </Field>
      </div>
      <Field label="Notes">
        {(id) => <TextArea id={id} rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />}
      </Field>
    </FormDialog>
  )
}
