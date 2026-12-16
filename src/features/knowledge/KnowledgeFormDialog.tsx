import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import type { KnowledgeEntry, KnowledgeType } from '@/types'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { KNOWLEDGE_TYPE, optionsFrom } from '@/components/ui/badges'
import { useCreateKnowledge, useUpdateKnowledge } from './hooks'

const csv = (s: string) =>
  s
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)

const TEMPLATE: Partial<Record<KnowledgeType, string>> = {
  lesson: '## What happened\n\n## What we learned\n\n## Next time\n- ',
}
const DEFAULT_TEMPLATE = '## Symptom\n\n## Cause\n\n## Steps\n- '

/**
 * Create or edit a knowledge entry. Body is Markdown (headings, lists, `code`, **bold**).
 * `defaultType` for a new one; `stay`: after creating, stay on this page instead of opening it.
 */
export function KnowledgeFormDialog({ entry, onClose, defaultType = 'troubleshooting', stay = false }: { entry?: KnowledgeEntry; onClose: () => void; defaultType?: KnowledgeType; stay?: boolean }) {
  const navigate = useNavigate()
  const create = useCreateKnowledge()
  const update = useUpdateKnowledge(entry?.id ?? '')
  const mutation = entry ? update : create

  const [type, setType] = useState<KnowledgeType>(entry?.type ?? defaultType)
  const [title, setTitle] = useState(entry?.title ?? '')
  const [summary, setSummary] = useState(entry?.summary ?? '')
  const [body, setBody] = useState(entry?.body ?? TEMPLATE[defaultType] ?? DEFAULT_TEMPLATE)
  const [products, setProducts] = useState(entry?.products.join(', ') ?? '')
  const [firmware, setFirmware] = useState(entry?.firmwareVersions.join(', ') ?? '')
  const [tags, setTags] = useState(entry?.tags.join(', ') ?? '')
  const valid = title.trim() && summary.trim()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!valid) return
    const fields = {
      type,
      title: title.trim(),
      summary: summary.trim(),
      body: body.trim(),
      products: csv(products),
      firmwareVersions: csv(firmware),
      tags: csv(tags).map((t) => t.toLowerCase()),
    }
    if (entry) update.mutate(fields, { onSuccess: onClose })
    else
      create.mutate(
        { ...fields, links: [] },
        {
          onSuccess: (created) => {
            onClose()
            if (!stay) navigate(`/knowledge/${created.id}`)
          },
        },
      )
  }

  return (
    <Modal
      size="lg"
      title={entry ? `Edit ${entry.key}` : 'New Knowledge Entry'}
      description={entry ? undefined : 'Write it once so the next investigation starts from here.'}
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" type="submit" form="kb-form" disabled={!valid || mutation.isPending}>
            {entry ? 'Save' : 'Create entry'}
          </Button>
        </>
      }
    >
      <form id="kb-form" onSubmit={submit} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-[180px_1fr]">
          <Field label="Type">
            {(id) => <SelectInput id={id} options={optionsFrom(KNOWLEDGE_TYPE)} value={type} onChange={(e) => setType(e.target.value as KnowledgeType)} />}
          </Field>
          <Field label="Title" required>
            {(id) => <TextInput id={id} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} />}
          </Field>
        </div>
        <Field label="Summary" required hint="One or two sentences; shown in search results.">
          {(id) => <TextArea id={id} rows={2} value={summary} onChange={(e) => setSummary(e.target.value)} />}
        </Field>
        <Field label="Body" hint="Markdown: ## headings, - lists, `code`, **bold**.">
          {(id) => <TextArea id={id} rows={8} value={body} onChange={(e) => setBody(e.target.value)} className="font-mono" />}
        </Field>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Products" hint="Comma separated">
            {(id) => <TextInput id={id} value={products} onChange={(e) => setProducts(e.target.value)} placeholder="Harmony Direct, SpinAir" />}
          </Field>
          <Field label="Firmware versions" hint="Comma separated">
            {(id) => <TextInput id={id} value={firmware} onChange={(e) => setFirmware(e.target.value)} placeholder="2.4.0, 2.4.1" className="font-mono" />}
          </Field>
          <Field label="Tags" hint="Comma separated">
            {(id) => <TextInput id={id} value={tags} onChange={(e) => setTags(e.target.value)} placeholder="ocpp, ccs2" />}
          </Field>
        </div>
        {mutation.isError && <p className="text-2xs text-danger-ink">{mutation.error.message}</p>}
      </form>
    </Modal>
  )
}
