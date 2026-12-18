import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import type { BadgeSpec } from '@/components/ui/badges'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextArea } from '@/components/ui/form'

interface StatusChangeProps<S extends string> {
  recordKey: string
  current: S
  /** Ordered workflow; the next status is offered as the primary action. */
  statuses: S[]
  specs: Record<S, BadgeSpec>
  onChange: (to: S, note: string) => Promise<unknown>
  pending?: boolean
}

/**
 * Moves a case through its workflow. The next step is the primary button; any other status is
 * reachable from the select. Each change asks for an optional note that lands on the timeline.
 */
export function StatusChange<S extends string>({ recordKey, current, statuses, specs, onChange, pending }: StatusChangeProps<S>) {
  const [target, setTarget] = useState<S | null>(null)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const next = statuses[statuses.indexOf(current) + 1]

  const close = () => {
    setTarget(null)
    setNote('')
    setError('')
  }
  const confirm = () => {
    if (!target) return
    onChange(target, note).then(close, (e: Error) => setError(e.message))
  }

  return (
    <>
      <div className="flex items-center gap-2">
        {next && (
          <Button size="sm" variant="primary" disabled={pending} onClick={() => setTarget(next)}>
            <ArrowRight className="size-3.5" aria-hidden />
            Move to {specs[next].label.toLowerCase()}
          </Button>
        )}
        <label className="sr-only" htmlFor={`status-${recordKey}`}>
          Set status
        </label>
        <select
          id={`status-${recordKey}`}
          value=""
          disabled={pending}
          onChange={(e) => e.target.value && setTarget(e.target.value as S)}
          className="h-7 rounded-sm border border-border-strong bg-surface px-2 text-xs text-fg outline-none focus:border-ring focus:ring-1 focus:ring-ring"
        >
          <option value="">Set status…</option>
          {statuses
            .filter((s) => s !== current)
            .map((s) => (
              <option key={s} value={s}>
                {specs[s].label}
              </option>
            ))}
        </select>
      </div>
      {target && (
        <Modal
          title={`${recordKey}: ${specs[current].label} → ${specs[target].label}`}
          onClose={close}
          footer={
            <>
              <Button size="sm" onClick={close}>
                Cancel
              </Button>
              <Button size="sm" variant="primary" disabled={pending} onClick={confirm}>
                Change status
              </Button>
            </>
          }
        >
          <Field label="Note" hint="Optional. Goes on the activity timeline.">
            {(id) => <TextArea id={id} autoFocus rows={2} value={note} onChange={(e) => setNote(e.target.value)} />}
          </Field>
          {error && <p className="mt-2 text-2xs text-danger-ink">{error}</p>}
        </Modal>
      )}
    </>
  )
}
