import { useState } from 'react'
import { Check, Copy } from 'lucide-react'

/** Monospace value (path, URL, command) with a copy-to-clipboard button. */
export function CopyText({ value, label = 'value' }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  const copy = () =>
    navigator.clipboard?.writeText(value).then(
      () => {
        setCopied(true)
        setTimeout(() => setCopied(false), 1500)
      },
      () => undefined,
    )
  return (
    <span className="flex min-w-0 items-center gap-2">
      <code className="break-all rounded bg-surface-3 px-1.5 py-0.5 font-mono text-2xs text-fg">{value}</code>
      <button type="button" onClick={copy} className="shrink-0 rounded p-1 text-fg-subtle hover:bg-surface-2 hover:text-fg" aria-label={`Copy ${label}`} title={`Copy ${label}`}>
        {copied ? <Check className="size-3.5 text-success-ink" /> : <Copy className="size-3.5" />}
      </button>
    </span>
  )
}
