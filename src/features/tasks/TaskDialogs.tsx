import { useState, type FormEvent } from 'react'
import type { Task } from '@/types'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextInput } from '@/components/ui/form'
import { useTaskOp } from './hooks'

type TaskSummary = Pick<Task, 'id' | 'key' | 'title'>

interface PauseDialogProps {
  /** The task being paused. */
  task: Task
  /** When set, the paused task is being interrupted by this one, which starts afterwards. */
  switchTo?: TaskSummary
  onDone: () => void
}

/** Pausing always asks for one line on where work stopped, so it can be picked up cold later. */
export function PauseDialog({ task, switchTo, onDone }: PauseDialogProps) {
  const op = useTaskOp()
  const [note, setNote] = useState('')

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const trimmed = note.trim()
    if (!trimmed) return
    op.mutate(switchTo ? { kind: 'switch', fromId: task.id, note: trimmed, toId: switchTo.id } : { kind: 'pause', id: task.id, note: trimmed }, {
      onSuccess: onDone,
    })
  }

  return (
    <Modal
      title={switchTo ? `Switch to ${switchTo.key}` : `Pause ${task.key}`}
      description={
        switchTo
          ? `You're still on ${task.key}: ${task.title}. Leave one line on where you stopped before switching.`
          : `${task.title}. One line on where you stopped, so you can pick it up cold.`
      }
      onClose={onDone}
      footer={
        <>
          <Button size="sm" onClick={onDone}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="pause-task" disabled={!note.trim() || op.isPending}>
            {switchTo ? `Pause & start ${switchTo.key}` : 'Pause'}
          </Button>
        </>
      }
    >
      <form id="pause-task" onSubmit={submit} className="space-y-2">
        <Field label="Where did you stop?" required hint={task.resumeNote ? `Previous note: ${task.resumeNote}` : 'e.g. Steps 1–4 done; next: repeat with door interlock open.'}>
          {(id) => <TextInput id={id} autoFocus maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />}
        </Field>
        {op.isError && <p className="text-2xs text-danger-ink">{op.error.message}</p>}
      </form>
    </Modal>
  )
}

/** Blocking records why and who it's waiting on; if work had started, also where it stopped. */
export function BlockDialog({ task, onDone }: { task: Task; onDone: () => void }) {
  const op = useTaskOp()
  const [reason, setReason] = useState('')
  const [waitingOn, setWaitingOn] = useState(task.waitingOn ?? '')
  const [resumeNote, setResumeNote] = useState('')
  const started = task.status === 'in_progress'

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!reason.trim()) return
    op.mutate({ kind: 'block', id: task.id, input: { reason, waitingOn, resumeNote } }, { onSuccess: onDone })
  }

  return (
    <Modal
      title={`Block ${task.key}`}
      description={task.title}
      onClose={onDone}
      footer={
        <>
          <Button size="sm" onClick={onDone}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="block-task" disabled={!reason.trim() || op.isPending}>
            Mark blocked
          </Button>
        </>
      }
    >
      <form id="block-task" onSubmit={submit} className="space-y-3">
        <Field label="Blocked because" required>
          {(id) => <TextInput id={id} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Need 32 A programmable load; bench maxes at 25 A" />}
        </Field>
        <Field label="Waiting on" hint="Person or team. Shows under Waiting on Others.">
          {(id) => <TextInput id={id} value={waitingOn} onChange={(e) => setWaitingOn(e.target.value)} placeholder="e.g. Lab infra (Vikram)" />}
        </Field>
        {started && (
          <Field label="Where did you stop?" hint={task.resumeNote ? `Previous note: ${task.resumeNote}` : undefined}>
            {(id) => <TextInput id={id} value={resumeNote} onChange={(e) => setResumeNote(e.target.value)} />}
          </Field>
        )}
        {op.isError && <p className="text-2xs text-danger-ink">{op.error.message}</p>}
      </form>
    </Modal>
  )
}
