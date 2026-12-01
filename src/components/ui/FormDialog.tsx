import { useId, type FormEvent, type ReactNode } from 'react'
import { Button } from './Button'
import { Modal } from './Modal'

interface FormDialogProps {
  title: string
  description?: string
  submitLabel: string
  /** Submit is disabled until valid. */
  valid: boolean
  pending?: boolean
  error?: string
  onSubmit: () => void
  onClose: () => void
  size?: 'md' | 'lg'
  children: ReactNode
}

/** Modal + form + Cancel/Submit footer. Enter submits; the fields go in `children`. */
export function FormDialog({ title, description, submitLabel, valid, pending, error, onSubmit, onClose, size, children }: FormDialogProps) {
  const formId = useId()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (valid && !pending) onSubmit()
  }
  return (
    <Modal
      size={size}
      title={title}
      description={description}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form={formId} disabled={!valid || pending}>
            {submitLabel}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} className="space-y-3">
        {children}
        {error && <p className="text-2xs text-danger-ink">{error}</p>}
      </form>
    </Modal>
  )
}
