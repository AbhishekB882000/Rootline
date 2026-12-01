import type { ReactNode } from 'react'

/** Inline: `code` and **bold**. Built as React nodes, never HTML strings. */
function inline(text: string): ReactNode[] {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map((part, i) => {
    if (part.startsWith('`') && part.endsWith('`') && part.length > 1)
      return (
        <code key={i} className="rounded bg-surface-3 px-1 font-mono text-[0.92em]">
          {part.slice(1, -1)}
        </code>
      )
    if (part.startsWith('**') && part.endsWith('**') && part.length > 3) return <strong key={i}>{part.slice(2, -2)}</strong>
    return part
  })
}

type Block = { kind: 'h2' | 'h3' | 'p'; text: string } | { kind: 'ul' | 'ol'; items: string[] }

function parse(src: string): Block[] {
  const blocks: Block[] = []
  for (const raw of src.split('\n')) {
    const line = raw.trimEnd()
    const last = blocks.at(-1)
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line)
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line)
    if (!line.trim()) blocks.push({ kind: 'p', text: '' })
    else if (line.startsWith('### ')) blocks.push({ kind: 'h3', text: line.slice(4) })
    else if (line.startsWith('## ') || line.startsWith('# ')) blocks.push({ kind: 'h2', text: line.replace(/^#+\s/, '') })
    else if (bullet) {
      if (last?.kind === 'ul') last.items.push(bullet[1])
      else blocks.push({ kind: 'ul', items: [bullet[1]] })
    } else if (numbered) {
      if (last?.kind === 'ol') last.items.push(numbered[1])
      else blocks.push({ kind: 'ol', items: [numbered[1]] })
    }
    else if (last?.kind === 'p' && last.text) last.text += ` ${line.trim()}`
    else blocks.push({ kind: 'p', text: line.trim() })
  }
  return blocks.filter((b) => b.kind !== 'p' || b.text)
}

/** Minimal Markdown (headings, lists, paragraphs, inline code/bold) for knowledge entries. */
export function Markdown({ source }: { source: string }) {
  return (
    <div className="space-y-2 text-xs leading-relaxed text-fg">
      {parse(source).map((b, i) => {
        switch (b.kind) {
          case 'h2':
            return (
              <h2 key={i} className="pt-1 text-sm font-semibold text-fg">
                {inline(b.text)}
              </h2>
            )
          case 'h3':
            return (
              <h3 key={i} className="text-xs font-semibold text-fg">
                {inline(b.text)}
              </h3>
            )
          case 'ul':
            return (
              <ul key={i} className="list-disc space-y-0.5 pl-5">
                {b.items.map((t, j) => (
                  <li key={j}>{inline(t)}</li>
                ))}
              </ul>
            )
          case 'ol':
            return (
              <ol key={i} className="list-decimal space-y-0.5 pl-5">
                {b.items.map((t, j) => (
                  <li key={j}>{inline(t)}</li>
                ))}
              </ol>
            )
          case 'p':
            return <p key={i}>{inline(b.text)}</p>
        }
      })}
    </div>
  )
}
