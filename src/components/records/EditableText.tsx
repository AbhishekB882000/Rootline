import { useState } from 'react'
import { Pencil } from 'lucide-react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { TextArea } from '@/components/ui/form'

interface EditableTextProps {
  title: string
  value?: string
  placeholder: string
  onSave: (value: string) => Promise<unknown>
  info?: string
}

/** Panel with a text field that is read-only until "Edit". Used for root cause, containment, resolution… */
export function EditableText({ title, value, placeholder, onSave, info }: EditableTextProps) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const save = () => {
    if (draft === null) return
    setSaving(true)
    onSave(draft.trim()).then(
      () => {
        setDraft(null)
        setError('')
      },
      (e: Error) => setError(e.message),
    ).finally(() => setSaving(false))
  }

  return (
    <Panel
      title={title}
      info={info}
      actions={
        draft === null && (
          <Button size="sm" variant="ghost" onClick={() => setDraft(value ?? '')} aria-label={`Edit ${title}`}>
            <Pencil className="size-3.5" aria-hidden />
            Edit
          </Button>
        )
      }
    >
      {draft === null ? (
        value ? <p className="whitespace-pre-line text-xs leading-relaxed text-fg">{value}</p> : <p className="text-xs text-fg-subtle">{placeholder}</p>
      ) : (
        <div className="space-y-2">
          <TextArea autoFocus rows={3} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label={title} />
          <div className="flex justify-end gap-2">
            <Button size="sm" onClick={() => setDraft(null)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" disabled={saving} onClick={save}>
              Save
            </Button>
          </div>
          {error && <p className="text-2xs text-danger-ink">{error}</p>}
        </div>
      )}
    </Panel>
  )
}
