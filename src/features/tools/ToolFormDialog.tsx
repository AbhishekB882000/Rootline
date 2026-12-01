import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { Tool, ToolCategory, ToolIntegration } from '@/types'
import { toolsService, type ToolInput } from '@/services'
import { FormDialog } from '@/components/ui/FormDialog'
import { Field, SelectInput, TextArea, TextInput } from '@/components/ui/form'
import { TOOL_CATEGORY, TOOL_INTEGRATION, optionsFrom } from '@/components/ui/badges'
import { invalidateRecords } from '@/lib/queryKeys'

/** Add or edit a tool: what it's for, how to use it and where it lives. */
export function ToolFormDialog({ tool, onClose }: { tool?: Tool; onClose: () => void }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: (input: ToolInput) => (tool ? toolsService.update(tool.id, input) : toolsService.create(input)),
    onSuccess: () => invalidateRecords(client),
  })

  const [name, setName] = useState(tool?.name ?? '')
  const [category, setCategory] = useState<ToolCategory>(tool?.category ?? 'analysis')
  const [integration, setIntegration] = useState<ToolIntegration>(tool?.integration ?? 'documented')
  const [purpose, setPurpose] = useState(tool?.purpose ?? '')
  const [usage, setUsage] = useState(tool?.usage ?? '')
  const [location, setLocation] = useState(tool?.location ?? '')
  const [quickAccess, setQuickAccess] = useState(tool?.quickAccess ?? false)
  const [launcher, setLauncher] = useState(tool?.launcher ?? '')
  const [url, setUrl] = useState(tool?.url ?? '')
  const urlOk = !url.trim() || /^https?:\/\//i.test(url.trim())

  return (
    <FormDialog
      size="lg"
      title={tool ? `Edit ${tool.name}` : 'New Tool'}
      submitLabel={tool ? 'Save' : 'Add tool'}
      valid={Boolean(name.trim() && purpose.trim() && urlOk)}
      pending={save.isPending}
      error={save.error?.message ?? (urlOk ? undefined : 'Web UI address must start with http:// or https://')}
      onClose={onClose}
      onSubmit={() =>
        save.mutate(
          {
            name: name.trim(),
            category,
            integration,
            purpose: purpose.trim(),
            usage: usage.trim(),
            location: location.trim(),
            quickAccess,
            launcher: launcher.trim() || undefined,
            url: url.trim() || undefined,
          },
          {
            onSuccess: (saved) => {
              onClose()
              if (!tool) navigate(`/tools/${saved.id}`)
            },
          },
        )
      }
    >
      <Field label="Name" required>
        {(id) => <TextInput id={id} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Category">
          {(id) => <SelectInput id={id} options={optionsFrom(TOOL_CATEGORY)} value={category} onChange={(e) => setCategory(e.target.value as ToolCategory)} />}
        </Field>
        <Field label="Integration" hint="Integrated = Launch starts it from the portal">
          {(id) => <SelectInput id={id} options={optionsFrom(TOOL_INTEGRATION)} value={integration} onChange={(e) => setIntegration(e.target.value as ToolIntegration)} />}
        </Field>
      </div>
      <Field label="Purpose" required>
        {(id) => <TextInput id={id} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="What it is used for, in one line" />}
      </Field>
      <Field label="Usage" hint="Setup, settings, gotchas">
        {(id) => <TextArea id={id} rows={4} value={usage} onChange={(e) => setUsage(e.target.value)} />}
      </Field>
      <Field label="Location" hint="Install path, share, URL or bench">
        {(id) => <TextInput id={id} value={location} onChange={(e) => setLocation(e.target.value)} className="font-mono" />}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Launcher" hint="A .bat/.cmd/.exe: full path, or a file name inside Location">
          {(id) => <TextInput id={id} value={launcher} onChange={(e) => setLauncher(e.target.value)} className="font-mono" />}
        </Field>
        <Field label="Web UI address" hint="If it has a web dashboard, e.g. http://localhost:8000/">
          {(id) => <TextInput id={id} value={url} onChange={(e) => setUrl(e.target.value)} className="font-mono" />}
        </Field>
      </div>
      <label className="flex items-center gap-1.5 text-xs text-fg-muted">
        <input type="checkbox" checked={quickAccess} onChange={(e) => setQuickAccess(e.target.checked)} className="accent-[var(--accent)]" />
        Show under Quick Tools on the dashboard
      </label>
    </FormDialog>
  )
}
