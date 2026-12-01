import { useState } from 'react'
import type { DeleteImpact, ValidationTarget } from '@/services'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/Button'
import { Field, TextInput } from '@/components/ui/form'
import { useDeleteImpact, useDeleteRecord } from './hooks'

const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

function impactLines(impact: DeleteImpact, target: ValidationTarget): string[] {
  const removed: string[] = []
  if (target.type === 'test_plan' && impact.suites) removed.push(count(impact.suites, 'suite'))
  if (target.type !== 'test_case' && impact.cases) removed.push(count(impact.cases, 'test case'))
  if (impact.runs) removed.push(count(impact.runs, 'recorded run'))
  const out = removed.length ? [`Also deletes ${removed.join(', ')}.`] : []
  if (impact.linkedIssues) out.push(`${count(impact.linkedIssues, 'linked issue')} will stay, without the link.`)
  return out
}

interface DeleteRecordDialogProps {
  target: ValidationTarget
  recordKey: string
  title: string
  onClose: () => void
  /** Runs once deleted, e.g. to leave the record's own page. Defaults to closing the dialog. */
  onDeleted?: () => void
}

/** Deleting can't be undone, so it says what goes first. Losing recorded runs also needs the key typed. */
export function DeleteRecordDialog({ target, recordKey, title, onClose, onDeleted = onClose }: DeleteRecordDialogProps) {
  const { data: impact, isPending, error: loadError } = useDeleteImpact(target)
  const remove = useDeleteRecord(onDeleted)
  const [typed, setTyped] = useState('')
  const mustType = Boolean(impact?.runs)
  const ready = Boolean(impact) && (!mustType || typed.trim() === recordKey)

  return (
    <Modal
      title={`Delete ${recordKey}?`}
      description={title}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" className="bg-danger hover:bg-danger" disabled={!ready || remove.isPending} onClick={() => remove.mutate(target)}>
            Delete
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-xs text-fg">
        {isPending ? (
          <div className="h-10 animate-pulse rounded bg-surface-2" />
        ) : (
          <>
            {impact && impactLines(impact, target).map((line) => <p key={line}>{line}</p>)}
            <p className="text-fg-muted">This cannot be undone. The deletion is noted in the activity history.</p>
          </>
        )}
        {mustType && (
          <Field label={`Type "${recordKey}" to confirm`}>
            {(id) => <TextInput id={id} autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} />}
          </Field>
        )}
        {(loadError ?? remove.error) && <p className="text-2xs text-danger-ink">{(loadError ?? remove.error)?.message}</p>}
      </div>
    </Modal>
  )
}
