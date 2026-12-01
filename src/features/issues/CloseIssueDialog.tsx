import { useState } from 'react'
import { BookOpen } from 'lucide-react'
import type { Issue, KnowledgeType } from '@/types'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { KNOWLEDGE_TYPE, optionsFrom } from '@/components/ui/badges'
import { useChangeIssueStatus, useCreateKnowledgeEntry } from './hooks'

function draftBody(issue: Issue): string {
  return [
    `## Symptom\n${issue.actual}`,
    `## Affected\n${issue.chargerModel} (${issue.hwRevision}), FW ${issue.firmwareVersion}. ${issue.impact}`,
    `## Root cause\n${issue.rootCause ?? '—'}`,
    `## Fix\n${issue.fixVersion ? `Fixed in FW ${issue.fixVersion}.` : '—'}`,
    `## Verification\n${issue.verification?.notes ?? '—'}`,
  ].join('\n\n')
}

/**
 * Closing an issue prompts for a KnowledgeEntry (UX principle), prefilled from the issue
 * so saving the RCA takes seconds. Skipping is allowed but deliberate.
 */
export function CloseIssueDialog({ issue, onDone }: { issue: Issue; onDone: () => void }) {
  const changeStatus = useChangeIssueStatus(issue.id)
  const createEntry = useCreateKnowledgeEntry()

  const [type, setType] = useState<KnowledgeType>(issue.rootCause ? 'rca' : 'known_issue')
  const [title, setTitle] = useState(`${issue.rootCause ? 'RCA' : 'Known issue'}: ${issue.title}`)
  const [summary, setSummary] = useState(issue.rootCause ?? '')
  const [body, setBody] = useState(() => draftBody(issue))
  const [closingNote, setClosingNote] = useState('')

  const busy = changeStatus.isPending || createEntry.isPending
  const note = closingNote.trim() ? `Closed: ${closingNote.trim()}` : undefined

  const closeOnly = () => changeStatus.mutate({ to: 'closed', note }, { onSuccess: onDone })

  const closeAndSave = () =>
    changeStatus.mutate(
      { to: 'closed', note },
      {
        onSuccess: () =>
          createEntry.mutate(
            {
              type,
              title: title.trim(),
              summary: summary.trim(),
              body,
              products: [issue.product],
              firmwareVersions: [...new Set([issue.firmwareVersion, issue.fixVersion].filter((v): v is string => Boolean(v)))],
              tags: issue.tags,
              links: [{ type: 'issue', id: issue.id }, ...issue.links.filter((l) => l.type === 'test_case')],
            },
            // The new entry appears in this issue's Linked Records via the backlink.
            { onSuccess: onDone },
          ),
      },
    )

  return (
    <Modal
      size="lg"
      title={`Close ${issue.key}`}
      description="Save what was learned so the next investigation starts from here, not from zero."
      onClose={onDone}
      footer={
        <>
          <Button size="sm" variant="ghost" onClick={onDone} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" onClick={closeOnly} disabled={busy}>
            Close without KB entry
          </Button>
          <Button size="sm" variant="primary" onClick={closeAndSave} disabled={busy || !title.trim() || !summary.trim()}>
            <BookOpen className="size-3.5" aria-hidden />
            Close & save to Knowledge Base
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label="Closing note" hint="Optional; shown on the timeline.">
          {(id) => <TextInput id={id} value={closingNote} onChange={(e) => setClosingNote(e.target.value)} placeholder="e.g. Verified on 2.4.1, regression passed" />}
        </Field>

        <div className="rounded-md border border-accent/40 bg-accent-soft/40 p-3">
          <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-fg">
            <BookOpen className="size-3.5 text-accent-strong" aria-hidden />
            Knowledge Base entry
          </p>
          <div className="grid gap-3 sm:grid-cols-[160px_1fr]">
            <Field label="Type">
              {(id) => <SelectInput id={id} options={optionsFrom(KNOWLEDGE_TYPE)} value={type} onChange={(e) => setType(e.target.value as KnowledgeType)} />}
            </Field>
            <Field label="Title" required>
              {(id) => <TextInput id={id} value={title} onChange={(e) => setTitle(e.target.value)} />}
            </Field>
          </div>
          <Field label="Summary" required hint="One or two lines: the cause and the fix or workaround." className="mt-3">
            {(id) => <TextArea id={id} rows={2} value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="What caused it and what fixed it" />}
          </Field>
          <Field label="Details (Markdown)" className="mt-3">
            {(id) => <TextArea id={id} rows={8} value={body} onChange={(e) => setBody(e.target.value)} className="font-mono" />}
          </Field>
        </div>
        {(changeStatus.isError || createEntry.isError) && (
          <p className="text-2xs text-danger-ink">{(changeStatus.error ?? createEntry.error)?.message}</p>
        )}
      </div>
    </Modal>
  )
}
