import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ExecutionResult, Priority, Severity, TestCase, TestPlan } from '@/types'
import { FIRMWARE_TBD, linksService } from '@/services'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, SelectInput, SuggestInput, TextArea, TextInput } from '@/components/ui/form'
import { EXECUTION_RESULT, PRIORITY, SEVERITY, optionsFrom } from '@/components/ui/badges'
import { queryKeys } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { useModels, useRecordExecution } from './hooks'

type RunResult = Exclude<ExecutionResult, 'not_executed'>
const RESULTS: RunResult[] = ['pass', 'fail', 'blocked']
const resultStyle: Record<RunResult, string> = {
  pass: 'border-success bg-success-soft text-success-ink',
  fail: 'border-danger bg-danger-soft text-danger-ink',
  blocked: 'border-major bg-major-soft text-major-ink',
}

interface RecordExecutionDialogProps {
  testCase: TestCase
  plan: TestPlan
  onClose: () => void
}

/**
 * Record a run with its firmware + HW config. A failure raises a linked issue pre-filled
 * from the case (or links an existing one), so a failed test never stays untracked.
 */
export function RecordExecutionDialog({ testCase, plan, onClose }: RecordExecutionDialogProps) {
  const record = useRecordExecution()
  const { data: models = [] } = useModels()
  const issueRefs = testCase.links.filter((l) => l.type === 'issue')
  const { data: linkedIssues = [] } = useQuery({ queryKey: queryKeys.links(issueRefs), queryFn: () => linksService.resolve(issueRefs) })
  const openIssues = linkedIssues.filter((i) => i.status !== 'closed')

  const productModels = models.filter((m) => m.product === plan.product)
  const [result, setResult] = useState<RunResult>('pass')
  const [modelName, setModelName] = useState('')
  const known = models.find((m) => m.model === modelName.trim())
  const [hwRevision, setHwRevision] = useState('')
  const [firmwareVersion, setFirmwareVersion] = useState(plan.targetFirmware === FIRMWARE_TBD ? '' : plan.targetFirmware)
  const [notes, setNotes] = useState('')
  const [retestOf, setRetestOf] = useState('')
  const [failMode, setFailMode] = useState<'new' | 'existing' | 'none'>('new')
  const [existingIssue, setExistingIssue] = useState('')
  const [issueTitle, setIssueTitle] = useState(plan.targetFirmware === FIRMWARE_TBD ? `${testCase.title} fails` : `${testCase.title} fails on FW ${plan.targetFirmware}`)
  const [severity, setSeverity] = useState<Severity>(testCase.priority === 'critical' ? 'critical' : 'major')
  const [priority, setPriority] = useState<Priority>(testCase.priority === 'low' ? 'medium' : testCase.priority)

  const failing = result === 'fail'
  const valid =
    Boolean(modelName.trim() && hwRevision.trim() && firmwareVersion.trim()) &&
    (!failing || failMode === 'none' || (failMode === 'new' ? issueTitle.trim() && notes.trim() : existingIssue)) &&
    (result !== 'blocked' || notes.trim())

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!valid) return
    record.mutate(
      {
        caseId: testCase.id,
        result,
        product: plan.product,
        chargerModel: modelName.trim(),
        hwRevision: hwRevision.trim(),
        firmwareVersion: firmwareVersion.trim(),
        notes: notes.trim() || undefined,
        retestOfIssueId: retestOf || undefined,
        issueId: failing && failMode === 'existing' ? existingIssue : undefined,
        raiseIssue: failing && failMode === 'new' ? { title: issueTitle.trim(), severity, priority, actual: notes.trim() } : undefined,
      },
      { onSuccess: onClose },
    )
  }

  return (
    <Modal
      size="lg"
      title={`Record result: ${testCase.key}`}
      description={`${testCase.title} · ${plan.key} ${plan.release}`}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="record-execution" disabled={!valid || record.isPending}>
            {failing && failMode === 'new' ? 'Record & raise issue' : 'Record result'}
          </Button>
        </>
      }
    >
      <form id="record-execution" onSubmit={submit} className="space-y-3">
        <div className="rounded-md bg-surface-2 p-2.5 text-xs">
          <p className="text-2xs font-semibold uppercase tracking-wider text-fg-subtle">Expected</p>
          <p className="mt-0.5 text-fg">{testCase.expected}</p>
        </div>

        <fieldset>
          <legend className="mb-1 text-2xs font-medium text-fg-muted">Result</legend>
          <div className="flex gap-2" role="radiogroup">
            {RESULTS.map((r) => (
              <button
                key={r}
                type="button"
                role="radio"
                aria-checked={result === r}
                onClick={() => setResult(r)}
                className={cn(
                  'h-8 flex-1 rounded-sm border text-xs font-semibold',
                  result === r ? resultStyle[r] : 'border-border-strong bg-surface text-fg-muted hover:bg-surface-2',
                )}
              >
                {EXECUTION_RESULT[r].label}
              </button>
            ))}
          </div>
        </fieldset>

        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Charger model" required>
            {(id) => <SuggestInput id={id} value={modelName} onChange={setModelName} suggestions={productModels.map((m) => m.model)} />}
          </Field>
          <Field label="HW revision" required>
            {(id) => <SuggestInput id={id} value={hwRevision} onChange={setHwRevision} suggestions={known?.hwRevisions ?? []} />}
          </Field>
          <Field label="Firmware" required>
            {(id) => <TextInput id={id} value={firmwareVersion} onChange={(e) => setFirmwareVersion(e.target.value)} className="font-mono" />}
          </Field>
        </div>

        {openIssues.length > 0 && (
          <Field label="Retest of issue" hint="The result is added to that issue's timeline.">
            {(id) => (
              <SelectInput
                id={id}
                placeholder="Not a retest"
                options={openIssues.map((i) => ({ value: i.ref.id, label: `${i.key} · ${i.title}` }))}
                value={retestOf}
                onChange={(e) => setRetestOf(e.target.value)}
              />
            )}
          </Field>
        )}

        <Field label={failing ? 'Actual result' : 'Notes'} required={failing ? failMode === 'new' : result === 'blocked'} hint={result === 'blocked' ? 'What is blocking the run?' : undefined}>
          {(id) => <TextArea id={id} rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={failing ? 'What actually happened, with numbers' : undefined} />}
        </Field>

        {failing && (
          <div className="space-y-3 rounded-md border border-danger/40 bg-danger-soft/30 p-3">
            <div className="flex flex-wrap gap-3 text-xs" role="radiogroup" aria-label="Issue for this failure">
              {(
                [
                  ['new', 'Raise new issue'],
                  ['existing', 'Link existing issue'],
                  ['none', 'No issue'],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className={cn('flex items-center gap-1.5', value === 'existing' && openIssues.length === 0 && 'opacity-50')}>
                  <input
                    type="radio"
                    name="fail-mode"
                    checked={failMode === value}
                    disabled={value === 'existing' && openIssues.length === 0}
                    onChange={() => setFailMode(value)}
                    className="accent-[var(--accent)]"
                  />
                  {label}
                </label>
              ))}
            </div>
            {failMode === 'new' && (
              <>
                <Field label="Issue title" required>
                  {(id) => <TextInput id={id} value={issueTitle} onChange={(e) => setIssueTitle(e.target.value)} />}
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Severity">
                    {(id) => <SelectInput id={id} options={optionsFrom(SEVERITY)} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} />}
                  </Field>
                  <Field label="Priority">
                    {(id) => <SelectInput id={id} options={optionsFrom(PRIORITY)} value={priority} onChange={(e) => setPriority(e.target.value as Priority)} />}
                  </Field>
                </div>
                <p className="text-2xs text-fg-muted">Repro steps, expected result and HW/FW config are copied from the test case and this run.</p>
              </>
            )}
            {failMode === 'existing' && (
              <Field label="Issue" required>
                {(id) => (
                  <SelectInput
                    id={id}
                    placeholder="Select"
                    options={openIssues.map((i) => ({ value: i.ref.id, label: `${i.key} · ${i.title}` }))}
                    value={existingIssue}
                    onChange={(e) => setExistingIssue(e.target.value)}
                  />
                )}
              </Field>
            )}
            {failMode === 'none' && <p className="text-2xs text-danger-ink">This failure won't be tracked anywhere except this run.</p>}
          </div>
        )}

        {record.isError && <p className="text-2xs text-danger-ink">{record.error.message}</p>}
      </form>
    </Modal>
  )
}
