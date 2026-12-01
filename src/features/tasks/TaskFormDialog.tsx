import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import type { Priority, Task, TaskCategory } from '@/types'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { PRIORITY, TASK_CATEGORY, WORK_KIND, optionsFrom } from '@/components/ui/badges'
import { useCreateTask, useUpdateTask } from './hooks'
import { fromDateInput, resolveDue, toDateInput } from './due'

interface TaskFormDialogProps {
  /** Edit this task; omit to create a new one. */
  task?: Task
  onClose: () => void
}

/** Full create/edit form. Quick add covers the one-line case. */
export function TaskFormDialog({ task, onClose }: TaskFormDialogProps) {
  const navigate = useNavigate()
  const create = useCreateTask()
  const update = useUpdateTask(task?.id ?? '')
  const mutation = task ? update : create

  const [title, setTitle] = useState(task?.title ?? '')
  const [category, setCategory] = useState<TaskCategory>(task?.category ?? 'validation')
  const [priority, setPriority] = useState<Priority>(task?.priority ?? 'medium')
  const [planned, setPlanned] = useState(task?.planned ?? true)
  const [due, setDue] = useState(toDateInput(task ? task.dueDate : resolveDue('today')))
  const [waitingOn, setWaitingOn] = useState(task?.waitingOn ?? '')
  const [description, setDescription] = useState(task?.description ?? '')

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    const fields = {
      title: title.trim(),
      category,
      priority,
      planned,
      dueDate: fromDateInput(due),
      waitingOn: waitingOn.trim() || undefined,
      description: description.trim(),
    }
    if (task) update.mutate(fields, { onSuccess: onClose })
    else
      create.mutate(fields, {
        onSuccess: (created) => {
          onClose()
          navigate(`/tasks/${created.id}`)
        },
      })
  }

  return (
    <Modal
      title={task ? `Edit ${task.key}` : 'New Task'}
      description={task ? undefined : 'Mark interruptions as unplanned so their cost shows up in the weekly split.'}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="task-form" disabled={!title.trim() || mutation.isPending}>
            {task ? 'Save' : 'Create task'}
          </Button>
        </>
      }
    >
      <form id="task-form" onSubmit={submit} className="space-y-3">
        <Field label="Title" required>
          {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} />}
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Category">
            {(id) => <SelectInput id={id} options={optionsFrom(TASK_CATEGORY)} value={category} onChange={(e) => setCategory(e.target.value as TaskCategory)} />}
          </Field>
          <Field label="Priority">
            {(id) => <SelectInput id={id} options={optionsFrom(PRIORITY)} value={priority} onChange={(e) => setPriority(e.target.value as Priority)} />}
          </Field>
          <Field label="Work type">
            {(id) => (
              <SelectInput id={id} options={optionsFrom(WORK_KIND)} value={planned ? 'planned' : 'unplanned'} onChange={(e) => setPlanned(e.target.value === 'planned')} />
            )}
          </Field>
          <Field label="Due date">
            {(id) => <TextInput id={id} type="date" value={due} onChange={(e) => setDue(e.target.value)} />}
          </Field>
        </div>
        <Field label="Waiting on" hint="Person or team, if you need something from someone.">
          {(id) => <TextInput id={id} value={waitingOn} onChange={(e) => setWaitingOn(e.target.value)} placeholder="e.g. Firmware team (Rohit)" />}
        </Field>
        <Field label="Description">
          {(id) => <TextArea id={id} rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        {mutation.isError && <p className="text-2xs text-danger-ink">{mutation.error.message}</p>}
      </form>
    </Modal>
  )
}
