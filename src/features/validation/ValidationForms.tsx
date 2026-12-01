import { useState } from 'react'
import { useNavigate } from 'react-router'
import type { AutomationStatus, Priority, TestCase, TestPlan, TestSuite, TestType } from '@/types'
import { FormDialog } from '@/components/ui/FormDialog'
import { Field, SelectInput, SuggestInput, TextArea, TextInput } from '@/components/ui/form'
import { AUTOMATION_STATUS, PRIORITY, TEST_TYPE, optionsFrom } from '@/components/ui/badges'
import { lines } from '@/lib/text'
import { fromDateInput, toDateInput } from '@/features/tasks/due'
import { useModels, useValidationMutations } from './hooks'

const defaultRelease = (product: string, firmware: string) => `${product.trim()} FW ${firmware.trim()}`.trim()

/** A plan validates one release (product + target firmware) between two dates. Pass `plan` to edit it. */
export function PlanDialog({ plan, onClose }: { plan?: TestPlan; onClose: () => void }) {
  const navigate = useNavigate()
  const { createPlan, updatePlan } = useValidationMutations()
  const { data: models = [] } = useModels()
  const [name, setName] = useState(plan?.name ?? '')
  const [product, setProduct] = useState(plan?.product ?? '')
  const [targetFirmware, setTargetFirmware] = useState(plan?.targetFirmware ?? '')
  // A default release name stays blank, so it follows a changed product or firmware.
  const [release, setRelease] = useState(plan && plan.release !== defaultRelease(plan.product, plan.targetFirmware) ? plan.release : '')
  const [start, setStart] = useState(toDateInput(plan?.startDate ?? new Date().toISOString()))
  const [due, setDue] = useState(plan ? toDateInput(plan.dueDate) : '')
  const [active, setActive] = useState(true)
  const releaseName = release.trim() || defaultRelease(product, targetFirmware)
  const valid = Boolean(name.trim() && product.trim() && targetFirmware.trim() && start && due && due >= start)
  const saving = plan ? updatePlan : createPlan
  const fields = () => ({
    name: name.trim(),
    product: product.trim(),
    targetFirmware: targetFirmware.trim(),
    release: releaseName,
    startDate: fromDateInput(start) ?? new Date().toISOString(),
    dueDate: fromDateInput(due) ?? new Date().toISOString(),
  })

  return (
    <FormDialog
      title={plan ? `Edit ${plan.key}` : 'New Test Plan'}
      description={plan ? undefined : 'One plan per release you validate. Add suites and cases after creating it.'}
      submitLabel={plan ? 'Save changes' : 'Create plan'}
      valid={valid}
      pending={saving.isPending}
      error={saving.error?.message ?? (due && start && due < start ? 'Due date must be after the start date.' : undefined)}
      onClose={onClose}
      onSubmit={() => {
        if (plan) {
          updatePlan.mutate({ planId: plan.id, patch: fields() }, { onSuccess: onClose })
        } else {
          createPlan.mutate(
            { ...fields(), status: active ? 'active' : 'draft' },
            {
              onSuccess: (created) => {
                onClose()
                navigate(`/validation/${created.id}`)
              },
            },
          )
        }
      }}
    >
      <Field label="Plan name" required>
        {(id) => <TextInput id={id} autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. FW 3.1.0 release validation" />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Product" required>
          {(id) => <SuggestInput id={id} value={product} onChange={setProduct} suggestions={[...new Set(models.map((m) => m.product))]} />}
        </Field>
        <Field label="Target firmware" required>
          {(id) => <TextInput id={id} value={targetFirmware} onChange={(e) => setTargetFirmware(e.target.value)} className="font-mono" />}
        </Field>
        <Field label="Release name" hint={`Default: ${releaseName || 'product + FW'}`}>
          {(id) => <TextInput id={id} value={release} onChange={(e) => setRelease(e.target.value)} />}
        </Field>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Start" required>
          {(id) => <TextInput id={id} type="date" value={start} onChange={(e) => setStart(e.target.value)} />}
        </Field>
        <Field label="Due" required>
          {(id) => <TextInput id={id} type="date" value={due} onChange={(e) => setDue(e.target.value)} />}
        </Field>
        {!plan && (
          <Field label="Status">
            {(id) => (
              <SelectInput
                id={id}
                options={[
                  { value: 'active', label: 'Active (start testing)' },
                  { value: 'draft', label: 'Draft' },
                ]}
                value={active ? 'active' : 'draft'}
                onChange={(e) => setActive(e.target.value === 'active')}
              />
            )}
          </Field>
        )}
      </div>
    </FormDialog>
  )
}

export function SuiteDialog({ planId, suite, onClose }: { planId: string; suite?: TestSuite; onClose: () => void }) {
  const { createSuite, updateSuite } = useValidationMutations()
  const [name, setName] = useState(suite?.name ?? '')
  const [description, setDescription] = useState(suite?.description ?? '')
  const [standard, setStandard] = useState(suite?.standard ?? '')
  const saving = suite ? updateSuite : createSuite
  const fields = () => ({ name: name.trim(), description: description.trim(), standard: standard.trim() || undefined })
  return (
    <FormDialog
      title={suite ? `Edit ${suite.key}` : 'New Test Suite'}
      description="A group of related cases, e.g. OCPP compliance or safety & protection."
      submitLabel={suite ? 'Save changes' : 'Add suite'}
      valid={Boolean(name.trim())}
      pending={saving.isPending}
      error={saving.error?.message}
      onClose={onClose}
      onSubmit={() => {
        if (suite) updateSuite.mutate({ suiteId: suite.id, patch: fields() }, { onSuccess: onClose })
        else createSuite.mutate({ planId, ...fields() }, { onSuccess: onClose })
      }}
    >
      <Field label="Suite name" required>
        {(id) => <TextInput id={id} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Description">
        {(id) => <TextArea id={id} rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />}
      </Field>
      <Field label="Standard / reference">
        {(id) => <TextInput id={id} value={standard} onChange={(e) => setStandard(e.target.value)} placeholder="e.g. IEC 61851-1 Annex A" />}
      </Field>
    </FormDialog>
  )
}

export function CaseDialog({ suiteId, suiteName, testCase, onClose }: { suiteId: string; suiteName: string; testCase?: TestCase; onClose: () => void }) {
  const { createCase, updateCase } = useValidationMutations()
  const [title, setTitle] = useState(testCase?.title ?? '')
  const [objective, setObjective] = useState(testCase?.objective ?? '')
  const [preconditions, setPreconditions] = useState(testCase?.preconditions.join('\n') ?? '')
  const [steps, setSteps] = useState(testCase?.steps.join('\n') ?? '')
  const [expected, setExpected] = useState(testCase?.expected ?? '')
  const [priority, setPriority] = useState<Priority>(testCase?.priority ?? 'medium')
  const [regression, setRegression] = useState(testCase?.regression ?? false)
  const [testType, setTestType] = useState(testCase?.testType ?? '')
  const [automationStatus, setAutomationStatus] = useState(testCase?.automationStatus ?? '')
  const [testParameter, setTestParameter] = useState(testCase?.testParameter ?? '')
  const [parameterValue, setParameterValue] = useState(testCase?.parameterValue ?? '')
  const [parameterToConfirm, setParameterToConfirm] = useState(testCase?.parameterToConfirm ?? false)
  const [testInterface, setTestInterface] = useState(testCase?.testInterface ?? '')
  const [testEquipment, setTestEquipment] = useState(testCase?.testEquipment ?? '')
  const [standard, setStandard] = useState(testCase?.standard ?? '')
  const [source, setSource] = useState(testCase?.source ?? '')
  const [notes, setNotes] = useState(testCase?.notes ?? '')
  const [notesToConfirm, setNotesToConfirm] = useState(testCase?.notesToConfirm ?? false)
  const valid = Boolean(title.trim() && expected.trim())
  const saving = testCase ? updateCase : createCase
  const fields = () => ({
    title: title.trim(),
    objective: objective.trim(),
    preconditions: lines(preconditions),
    steps: lines(steps),
    expected: expected.trim(),
    priority,
    regression,
    testType: (testType || undefined) as TestType | undefined,
    automationStatus: (automationStatus || undefined) as AutomationStatus | undefined,
    testParameter: testParameter.trim() || undefined,
    parameterValue: parameterValue.trim() || undefined,
    parameterToConfirm: parameterToConfirm || undefined,
    testInterface: testInterface.trim() || undefined,
    testEquipment: testEquipment.trim() || undefined,
    standard: standard.trim() || undefined,
    source: source.trim() || undefined,
    notes: notes.trim() || undefined,
    notesToConfirm: notesToConfirm || undefined,
  })

  return (
    <FormDialog
      size="lg"
      title={testCase ? `Edit ${testCase.key}` : 'New Test Case'}
      description={`In suite: ${suiteName}`}
      submitLabel={testCase ? 'Save changes' : 'Add case'}
      valid={valid}
      pending={saving.isPending}
      error={saving.error?.message}
      onClose={onClose}
      onSubmit={() => {
        if (testCase) updateCase.mutate({ caseId: testCase.id, patch: fields() }, { onSuccess: onClose })
        else createCase.mutate({ suiteId, input: fields() }, { onSuccess: onClose })
      }}
    >
      <Field label="Title" required>
        {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} />}
      </Field>
      <Field label="Objective">
        {(id) => <TextInput id={id} value={objective} onChange={(e) => setObjective(e.target.value)} />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Preconditions" hint="One per line">
          {(id) => <TextArea id={id} rows={testCase ? 7 : 3} value={preconditions} onChange={(e) => setPreconditions(e.target.value)} />}
        </Field>
        <Field label="Steps" hint="One per line">
          {(id) => <TextArea id={id} rows={testCase ? 7 : 3} value={steps} onChange={(e) => setSteps(e.target.value)} />}
        </Field>
      </div>
      <Field label="Expected result" required>
        {(id) => <TextArea id={id} rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} />}
      </Field>
      <div className="flex flex-wrap items-end gap-4">
        <Field label="Priority" className="w-40">
          {(id) => <SelectInput id={id} options={optionsFrom(PRIORITY)} value={priority} onChange={(e) => setPriority(e.target.value as Priority)} />}
        </Field>
        <label className="flex h-8 items-center gap-1.5 text-xs text-fg-muted">
          <input type="checkbox" checked={regression} onChange={(e) => setRegression(e.target.checked)} className="accent-[var(--accent)]" />
          Part of the regression set (re-run every release)
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Test type">
          {(id) => <SelectInput id={id} placeholder="Not set" options={optionsFrom(TEST_TYPE)} value={testType} onChange={(e) => setTestType(e.target.value as TestType)} />}
        </Field>
        <Field label="Automation status">
          {(id) => <SelectInput id={id} placeholder="Not set" options={optionsFrom(AUTOMATION_STATUS)} value={automationStatus} onChange={(e) => setAutomationStatus(e.target.value as AutomationStatus)} />}
        </Field>
        <Field label="Interface">
          {(id) => <TextInput id={id} value={testInterface} onChange={(e) => setTestInterface(e.target.value)} placeholder="e.g. CP, RS485" />}
        </Field>
        <Field label="Test parameter">
          {(id) => <TextInput id={id} value={testParameter} onChange={(e) => setTestParameter(e.target.value)} />}
        </Field>
        <Field label="Parameter value">
          {(id) => <TextInput id={id} value={parameterValue} onChange={(e) => setParameterValue(e.target.value)} />}
        </Field>
        <label className="flex h-8 items-center gap-1.5 self-end text-xs text-fg-muted">
          <input type="checkbox" checked={parameterToConfirm} onChange={(e) => setParameterToConfirm(e.target.checked)} className="accent-[var(--accent)]" />
          Value still to confirm
        </label>
        <Field label="Equipment">
          {(id) => <TextInput id={id} value={testEquipment} onChange={(e) => setTestEquipment(e.target.value)} />}
        </Field>
        <Field label="Standard / reference">
          {(id) => <TextInput id={id} value={standard} onChange={(e) => setStandard(e.target.value)} />}
        </Field>
        <Field label="Source">
          {(id) => <TextInput id={id} value={source} onChange={(e) => setSource(e.target.value)} />}
        </Field>
      </div>
      <Field label="Notes / assumptions">
        {(id) => <TextInput id={id} value={notes} onChange={(e) => setNotes(e.target.value)} />}
      </Field>
      <label className="flex items-center gap-1.5 text-xs text-fg-muted">
        <input type="checkbox" checked={notesToConfirm} onChange={(e) => setNotesToConfirm(e.target.checked)} className="accent-[var(--accent)]" />
        Note is an assumption still to confirm
      </label>
    </FormDialog>
  )
}
