import { useRef, useState, type ChangeEvent } from 'react'
import { useNavigate } from 'react-router'
import { Download, Upload } from 'lucide-react'
import type { ImportResult, ReadWorkbook } from '@/services'
import { Button } from '@/components/ui/Button'
import { FormDialog } from '@/components/ui/FormDialog'
import { Modal } from '@/components/ui/Modal'
import { StatTile } from '@/components/ui/StatTile'
import { Field, SelectInput, TextInput } from '@/components/ui/form'
import { fromDateInput, toDateInput } from '@/lib/format'
import { useExportPlan, useImportPreview, useImportWorkbook, usePlanSummaries, useReadWorkbook } from './hooks'

const NEW_PLAN = ''
const CHANGES_SHOWN = 40
const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

function ImportReview({ file, read, planId, onDone, onClose }: { file: string; read: ReadWorkbook; planId?: string; onDone: (r: ImportResult) => void; onClose: () => void }) {
  const { workbook, defaults, suggestedPlanId } = read
  const { data: plans = [] } = usePlanSummaries()
  const openPlans = plans.filter((s) => s.plan.status === 'draft' || s.plan.status === 'active')
  const [target, setTarget] = useState(planId ?? suggestedPlanId ?? NEW_PLAN)
  const [name, setName] = useState(defaults.name)
  const [product, setProduct] = useState(defaults.product)
  const [firmware, setFirmware] = useState(defaults.targetFirmware)
  const [start, setStart] = useState(toDateInput(defaults.startDate))
  const [due, setDue] = useState(toDateInput(defaults.dueDate))
  const { data: preview } = useImportPreview(file, workbook, target || undefined)
  const importing = useImportWorkbook()

  const isNew = target === NEW_PLAN
  const planValid = Boolean(name.trim() && product.trim() && firmware.trim() && start && due && due >= start)
  const hasChanges = Boolean(preview && (preview.newSuites || preview.changedSuites || preview.newCases || preview.changedCases.length || preview.newQuestions || preview.changedQuestions || preview.runs || preview.planFields.length))
  const dateError = isNew && due && start && due < start ? 'Due date must be after the start date.' : undefined

  return (
    <FormDialog
      size="lg"
      title="Import from Excel"
      description={`${file}: ${count(workbook.suites.length, 'suite')}, ${count(workbook.cases.length, 'case')}, ${count(workbook.questions.length, 'question')}`}
      submitLabel={isNew ? 'Create plan' : 'Apply changes'}
      valid={hasChanges && (!isNew || planValid)}
      pending={importing.isPending}
      error={importing.error?.message ?? dateError}
      onClose={onClose}
      onSubmit={() =>
        importing.mutate(
          {
            workbook,
            planId: target || undefined,
            fileName: file,
            newPlan: {
              ...defaults,
              name: name.trim(),
              product: product.trim(),
              targetFirmware: firmware.trim(),
              release: firmware.trim() === defaults.targetFirmware && product.trim() === defaults.product ? defaults.release : `${product.trim()} FW ${firmware.trim()}`,
              startDate: fromDateInput(start) ?? defaults.startDate,
              dueDate: fromDateInput(due) ?? defaults.dueDate,
            },
          },
          { onSuccess: onDone },
        )
      }
    >
      <Field label="Import into">
        {(id) => (
          <SelectInput
            id={id}
            placeholder="A new test plan"
            options={openPlans.map((s) => ({ value: s.plan.id, label: `${s.plan.key} · ${s.plan.name}` }))}
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          />
        )}
      </Field>

      {isNew && (
        <>
          <Field label="Plan name" required>
            {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value)} />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-4">
            <Field label="Product" required>
              {(id) => <TextInput id={id} value={product} onChange={(e) => setProduct(e.target.value)} />}
            </Field>
            <Field label="Target firmware" required>
              {(id) => <TextInput id={id} value={firmware} onChange={(e) => setFirmware(e.target.value)} className="font-mono" />}
            </Field>
            <Field label="Start" required>
              {(id) => <TextInput id={id} type="date" value={start} onChange={(e) => setStart(e.target.value)} />}
            </Field>
            <Field label="Due" required>
              {(id) => <TextInput id={id} type="date" value={due} onChange={(e) => setDue(e.target.value)} />}
            </Field>
          </div>
        </>
      )}

      {!preview ? (
        <div className="h-14 animate-pulse rounded-md bg-surface-2" />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <StatTile label="New cases" value={preview.newCases} tone="accent" />
            <StatTile label="Changed" value={preview.changedCases.length} tone="major" />
            <StatTile label="Unchanged" value={preview.unchangedCases} tone="neutral" />
            <StatTile label="Results to record" value={preview.runs} tone="info" />
            <StatTile label="Not in file (kept)" value={preview.notInFile} tone="neutral" />
          </div>
          <p className="text-2xs text-fg-muted">
            {[
              preview.newSuites > 0 && count(preview.newSuites, 'new suite'),
              preview.changedSuites > 0 && `${count(preview.changedSuites, 'suite')} edited`,
              preview.newQuestions > 0 && count(preview.newQuestions, 'new question'),
              preview.changedQuestions > 0 && `${count(preview.changedQuestions, 'question')} edited`,
              preview.planFields.length > 0 && `plan ${preview.planFields.join(', ')} changed`,
            ]
              .filter(Boolean)
              .join(' · ') || (hasChanges ? '' : 'Nothing in this file differs from the plan.')}
            {preview.notInFile > 0 && ' Cases missing from the file are not deleted.'}
          </p>

          {preview.changedCases.length > 0 && (
            <div>
              <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-fg-subtle">What will change</h3>
              <ul className="max-h-40 divide-y divide-border overflow-y-auto rounded-md border border-border text-xs">
                {preview.changedCases.slice(0, CHANGES_SHOWN).map((c) => (
                  <li key={c.key} className="flex gap-2 px-2.5 py-1.5">
                    <span className="shrink-0 font-mono text-2xs font-semibold text-accent-strong">{c.key}</span>
                    <span className="min-w-0 flex-1 truncate text-fg">{c.title}</span>
                    <span className="shrink-0 text-2xs text-fg-muted">{c.fields.join(', ')}</span>
                  </li>
                ))}
                {preview.changedCases.length > CHANGES_SHOWN && <li className="px-2.5 py-1.5 text-2xs text-fg-muted">and {preview.changedCases.length - CHANGES_SHOWN} more</li>}
              </ul>
            </div>
          )}

          {preview.problems.length > 0 && (
            <div>
              <h3 className="mb-1 text-2xs font-semibold uppercase tracking-wider text-danger-ink">{count(preview.problems.length, 'row problem')}: these won't be imported as written</h3>
              <ul className="max-h-32 divide-y divide-border overflow-y-auto rounded-md border border-danger/40 text-xs">
                {preview.problems.map((p, i) => (
                  <li key={i} className="px-2.5 py-1.5 text-fg">
                    <span className="text-2xs text-fg-muted">
                      {p.sheet} row {p.row}:
                    </span>{' '}
                    {p.message}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </FormDialog>
  )
}

function ImportDone({ result, onClose }: { result: ImportResult; onClose: () => void }) {
  const navigate = useNavigate()
  return (
    <Modal
      title="Import finished"
      description={`${result.planKey}${result.created ? ' created' : ' updated'}`}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Close
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              onClose()
              navigate(`/validation/${result.planId}`)
            }}
          >
            Open plan
          </Button>
        </>
      }
    >
      <div className="space-y-2 text-xs text-fg">
        <p>
          {count(result.newCases, 'new case')}, {count(result.changedCases, 'case')} changed, {count(result.runs, 'result')} recorded.
        </p>
        {result.failedRuns > 0 && <p className="text-danger-ink">{count(result.failedRuns, 'failed run')} recorded without an issue. Open the case to raise one so the failure is tracked.</p>}
      </div>
    </Modal>
  )
}

/** Choose a file → review exactly what it would change → apply. Nothing is saved before the last step. */
function ImportExcelDialog({ planId, onClose }: { planId?: string; onClose: () => void }) {
  const [file, setFile] = useState('')
  const [result, setResult] = useState<ImportResult | null>(null)
  const read = useReadWorkbook()
  const fileRef = useRef<HTMLInputElement>(null)

  const choose = (e: ChangeEvent<HTMLInputElement>) => {
    const picked = e.target.files?.[0]
    e.target.value = ''
    if (!picked) return
    setFile(picked.name)
    read.mutate(picked)
  }

  if (result) return <ImportDone result={result} onClose={onClose} />
  if (read.data) return <ImportReview key={file} file={file} read={read.data} planId={planId} onDone={setResult} onClose={onClose} />

  return (
    <Modal
      title="Import from Excel"
      description="An .xlsx with a Test Cases sheet: a Rootline export you edited, or a workbook in the same layout."
      onClose={onClose}
      footer={
        <Button size="sm" onClick={onClose}>
          Cancel
        </Button>
      }
    >
      <div className="space-y-2">
        <Button size="sm" variant="primary" disabled={read.isPending} onClick={() => fileRef.current?.click()}>
          <Upload className="size-3.5" aria-hidden />
          {read.isPending ? `Reading ${file}…` : 'Choose file'}
        </Button>
        <input ref={fileRef} type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" className="hidden" aria-label="Excel file" onChange={choose} />
        <p className="text-2xs text-fg-muted">You will see what changes before anything is saved. Cases are matched by Case ID, and cases missing from the file are not deleted.</p>
        {read.isError && <p className="text-2xs text-danger-ink">{read.error.message}</p>}
      </div>
    </Modal>
  )
}

function ExportExcelDialog({ initialPlanId, onClose }: { initialPlanId?: string; onClose: () => void }) {
  const { data: plans = [] } = usePlanSummaries()
  const [chosen, setChosen] = useState(initialPlanId ?? '')
  const exporting = useExportPlan()
  const planId = chosen || plans[0]?.plan.id || ''
  return (
    <FormDialog
      title="Export to Excel"
      description="Every case with its current values and latest result. Edit it and import it back."
      submitLabel="Download .xlsx"
      valid={Boolean(planId)}
      pending={exporting.isPending}
      error={exporting.error?.message}
      onClose={onClose}
      onSubmit={() => exporting.mutate(planId, { onSuccess: onClose })}
    >
      <Field label="Test plan">
        {(id) => <SelectInput id={id} options={plans.map((s) => ({ value: s.plan.id, label: `${s.plan.key} · ${s.plan.name}` }))} value={planId} onChange={(e) => setChosen(e.target.value)} />}
      </Field>
    </FormDialog>
  )
}

interface ExcelActionsProps {
  /** On a plan page: export that plan straight away, and import into it by default. */
  planId?: string
  /** Pre-selects a plan when choosing one, e.g. the one filtered on. */
  defaultPlanId?: string
  canImport?: boolean
  canExport?: boolean
}

/** The Import and Export buttons of a validation page. */
export function ExcelActions({ planId, defaultPlanId, canImport = true, canExport = true }: ExcelActionsProps) {
  const [dialog, setDialog] = useState<'import' | 'export' | null>(null)
  const exporting = useExportPlan()
  const close = () => setDialog(null)
  return (
    <>
      {exporting.isError && <span className="self-center text-2xs text-danger-ink">{exporting.error.message}</span>}
      {canImport && (
        <Button size="sm" onClick={() => setDialog('import')}>
          <Upload className="size-3.5" aria-hidden />
          Import from Excel
        </Button>
      )}
      <Button size="sm" disabled={!canExport || exporting.isPending} onClick={() => (planId ? exporting.mutate(planId) : setDialog('export'))}>
        <Download className="size-3.5" aria-hidden />
        {exporting.isPending ? 'Exporting…' : 'Export to Excel'}
      </Button>
      {dialog === 'import' && <ImportExcelDialog planId={planId} onClose={close} />}
      {dialog === 'export' && <ExportExcelDialog initialPlanId={defaultPlanId} onClose={close} />}
    </>
  )
}
