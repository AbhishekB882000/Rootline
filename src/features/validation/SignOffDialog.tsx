import { useState } from 'react'
import { CheckCircle2, XCircle } from 'lucide-react'
import type { PlanDetail } from '@/services'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextArea } from '@/components/ui/form'
import { percent } from '@/lib/format'
import { useSignOff } from './hooks'

/** Release sign-off with a readiness checklist. Signing off with open risks requires a written justification. */
export function SignOffDialog({ detail, onClose }: { detail: PlanDetail; onClose: () => void }) {
  const { summary, regression, openIssues } = detail
  const signOff = useSignOff(summary.plan.id)
  const [note, setNote] = useState('')

  const checks = [
    { ok: summary.counts.not_executed === 0, text: `All cases executed (${summary.counts.not_executed} not run)` },
    { ok: summary.counts.fail === 0, text: `No failing cases (${summary.counts.fail} failing)` },
    { ok: summary.counts.blocked === 0, text: `No blocked cases (${summary.counts.blocked} blocked)` },
    { ok: regression.passed === regression.total, text: `Regression set passing (${regression.passed}/${regression.total})` },
    { ok: openIssues.length === 0, text: `No open issues from this plan (${openIssues.length} open)` },
  ]
  const clean = checks.every((c) => c.ok)

  return (
    <Modal
      title={`Sign off ${summary.plan.release}`}
      description={`${summary.plan.key} · pass rate ${percent(summary.passRate)} · ${summary.counts.pass}/${summary.totalCases} cases passing`}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" disabled={(!clean && !note.trim()) || signOff.isPending} onClick={() => signOff.mutate(note, { onSuccess: onClose })}>
            {clean ? 'Sign off release' : 'Sign off with known risks'}
          </Button>
        </>
      }
    >
      <ul className="space-y-1.5">
        {checks.map((c) => (
          <li key={c.text} className="flex items-center gap-2 text-xs">
            {c.ok ? <CheckCircle2 className="size-4 shrink-0 text-success-ink" aria-label="Met" /> : <XCircle className="size-4 shrink-0 text-danger-ink" aria-label="Not met" />}
            <span className={c.ok ? 'text-fg' : 'font-medium text-fg'}>{c.text}</span>
          </li>
        ))}
      </ul>
      <div className="mt-3">
        <Field label={clean ? 'Note (optional)' : 'Why is it OK to release with these open?'} required={!clean}>
          {(id) => (
            <TextArea
              id={id}
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={clean ? undefined : 'e.g. ISS-113 occurs only with interlock toggled during E-stop; workaround in release notes, fix planned for 2.4.2.'}
            />
          )}
        </Field>
      </div>
      {signOff.isError && <p className="mt-2 text-2xs text-danger-ink">{signOff.error.message}</p>}
    </Modal>
  )
}
