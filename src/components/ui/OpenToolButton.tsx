import { ExternalLink } from 'lucide-react'

/** Opens a tool's web UI in a new tab. The tool must already be running (started with its launcher). */
export function OpenToolButton({ url, label = 'Open dashboard' }: { url: string; label?: string }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      title={`${url} (start the tool with its launcher first)`}
      className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-sm bg-accent px-2.5 text-xs font-medium text-accent-fg transition-colors hover:bg-accent-hover"
    >
      <ExternalLink className="size-3.5" aria-hidden />
      {label}
    </a>
  )
}
