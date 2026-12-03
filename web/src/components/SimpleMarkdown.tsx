import type { ReactNode } from 'react'

/** Render inline **bold** and `code` spans safely without raw HTML injection. */
function renderInline(text: string): ReactNode[] {
  const parts: ReactNode[] = []
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g
  let lastIndex = 0
  let key = 0

  for (const match of text.matchAll(pattern)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      parts.push(text.slice(lastIndex, idx))
    }
    const token = match[0]
    if (token.startsWith('**') && token.endsWith('**')) {
      parts.push(
        <strong key={key++} className="font-semibold text-text">
          {token.slice(2, -2)}
        </strong>,
      )
    } else if (token.startsWith('`') && token.endsWith('`')) {
      parts.push(
        <code
          key={key++}
          className="rounded bg-bg/80 px-1 py-0.5 font-mono text-[11px] text-accent"
        >
          {token.slice(1, -1)}
        </code>,
      )
    }
    lastIndex = idx + token.length
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex))
  }
  return parts
}

export function SimpleMarkdown({ content }: { content: string }) {
  const lines = content.split(/\r?\n/)
  const blocks: ReactNode[] = []
  let listItems: string[] = []
  let blockKey = 0

  const flushList = () => {
    if (listItems.length === 0) return
    blocks.push(
      <ul key={blockKey++} className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-muted">
        {listItems.map((item, idx) => (
          <li key={idx}>{renderInline(item)}</li>
        ))}
      </ul>,
    )
    listItems = []
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      continue
    }
    if (line.startsWith('- ') || line.startsWith('* ')) {
      listItems.push(line.slice(2).trim())
      continue
    }
    flushList()
    const headingMatch = /^#{1,3}\s+(.*)$/.exec(line)
    if (headingMatch) {
      blocks.push(
        <h3 key={blockKey++} className="text-xs font-semibold text-text">
          {renderInline(headingMatch[1] ?? '')}
        </h3>,
      )
    } else {
      blocks.push(
        <p key={blockKey++} className="text-xs leading-relaxed text-text">
          {renderInline(line)}
        </p>,
      )
    }
  }
  flushList()

  return <div className="space-y-2">{blocks}</div>
}
