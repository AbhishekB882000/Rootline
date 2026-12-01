import { useState } from 'react'
import { ArrowRight, CheckCircle2, RotateCcw } from 'lucide-react'
import type { Issue, IssueStatus } from '@/types'
import { ISSUE_TRANSITIONS } from '@/services'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, TextArea, TextInput } from '@/components/ui/form'
import { useChangeIssueStatus, useUpdateIssue } from './hooks'
import { CloseIssueDialog } from './CloseIssueDialog'

const ACTION_LABEL: Record<IssueStatus, string> = {
  new: 'Mark new',
  investigating: 'Start investigation',
  fix_pending: 'Root cause found — fix pending',
  fix_available: 'Fix available',
  verifying: 'Start verification',
  closed: 'Close issue',
  reopened: 'Reopen',
}

/** Buttons for the allowed next statuses. Close and reopen open dialogs. */
export function StatusActions({ issue }: { issue: Issue }) {
  const changeStatus = useChangeIssueStatus(issue.id)
  const updateIssue = useUpdateIssue(issue.id)
  const [dialog, setDialog] = useState<'close' | 'reopen' | 'fix' | null>(null)
  const [note, setNote] = useState('')
  const [fixVersion, setFixVersion] = useState(issue.fixVersion ?? '')

  const run = (to: IssueStatus) => {
    if (to === 'closed') return setDialog('close')
    if (to === 'reopened') return setDialog('reopen')
    if (to === 'fix_available') return setDialog('fix')
    changeStatus.mutate({ to })
  }

  const closeDialog = () => {
    setDialog(null)
    setNote('')
  }

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        {ISSUE_TRANSITIONS[issue.status].map((to) => (
          <Button
            key={to}
            size="sm"
            variant={to !== 'reopened' && (to === 'closed' || to === ISSUE_TRANSITIONS[issue.status][0]) ? 'primary' : 'secondary'}
            onClick={() => run(to)}
            disabled={changeStatus.isPending}
          >
            {to === 'closed' ? <CheckCircle2 className="size-3.5" /> : to === 'reopened' ? <RotateCcw className="size-3.5" /> : <ArrowRight className="size-3.5" />}
            {ACTION_LABEL[to]}
          </Button>
        ))}
      </div>
      {changeStatus.isError && <p className="mt-1 text-2xs text-danger-ink">{changeStatus.error.message}</p>}

      {dialog === 'close' && <CloseIssueDialog issue={issue} onDone={closeDialog} />}

      {dialog === 'reopen' && (
        <Modal
          title={`Reopen ${issue.key}`}
          description="Why is it being reopened? This goes on the timeline."
          onClose={closeDialog}
          footer={
            <>
              <Button size="sm" onClick={closeDialog}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={!note.trim() || changeStatus.isPending}
                onClick={() => changeStatus.mutate({ to: 'reopened', note: `Reopened: ${note.trim()}` }, { onSuccess: closeDialog })}
              >
                Reopen
              </Button>
            </>
          }
        >
          <Field label="Reason" required>
            {(id) => <TextArea id={id} autoFocus value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Fails with door interlock toggled on 2.4.1-rc2" />}
          </Field>
        </Modal>
      )}

      {dialog === 'fix' && (
        <Modal
          title={`Fix available for ${issue.key}`}
          description="Record which firmware contains the fix, so retest and regression target it."
          onClose={closeDialog}
          footer={
            <>
              <Button size="sm" onClick={closeDialog}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={!fixVersion.trim() || changeStatus.isPending}
                onClick={() =>
                  updateIssue.mutate(
                    { fixVersion: fixVersion.trim() },
                    {
                      onSuccess: () =>
                        changeStatus.mutate({ to: 'fix_available', note: `Fix available in FW ${fixVersion.trim()}` }, { onSuccess: closeDialog }),
                    },
                  )
                }
              >
                Mark fix available
              </Button>
            </>
          }
        >
          <Field label="Fix firmware version" required>
            {(id) => <TextInput id={id} autoFocus value={fixVersion} onChange={(e) => setFixVersion(e.target.value)} placeholder="e.g. 2.4.1" className="font-mono" />}
          </Field>
        </Modal>
      )}
    </>
  )
}
