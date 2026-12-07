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

function isPipeRow(line: string): boolean {
  return line.startsWith('|') && line.endsWith('|') && line.split('|').length >= 3
}

function isSeparatorRow(line: string): boolean {
  if (!isPipeRow(line)) return false
  const cells = line.slice(1, -1).split('|')
  return cells.every((cell) => /^[\s:-]+$/.test(cell.trim()) && cell.includes('-'))
}

function splitPipeRow(line: string): string[] {
  return line
    .slice(1, -1)
    .split('|')
    .map((cell) => cell.trim())
}

export function SimpleMarkdown({ content }: { content: string }) {
  const lines = content.split(/\r?\n/)
  const blocks: ReactNode[] = []
  let listItems: string[] = []
  let tableLines: string[] = []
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

  const flushTable = () => {
    if (tableLines.length === 0) return
    const rows = tableLines.filter((line) => !isSeparatorRow(line)).map(splitPipeRow)
    tableLines = []
    if (rows.length === 0) return
    const [header, ...body] = rows
    blocks.push(
      <div key={blockKey++} className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full border-collapse text-left font-mono text-[11px] tabular-nums">
          {header ? (
            <thead className="bg-panel text-[10px] uppercase text-muted">
              <tr>
                {header.map((cell, idx) => (
                  <th key={idx} className="border-b border-border px-2.5 py-1.5 font-medium">
                    {renderInline(cell)}
                  </th>
                ))}
              </tr>
            </thead>
          ) : null}
          {body.length > 0 ? (
            <tbody className="divide-y divide-border text-text">
              {body.map((row, rowIdx) => (
                <tr key={rowIdx} className="hover:bg-surface/35">
                  {row.map((cell, cellIdx) => (
                    <td key={cellIdx} className="whitespace-nowrap px-2.5 py-1.5">
                      {renderInline(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          ) : null}
        </table>
      </div>,
    )
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      flushTable()
      continue
    }
    if (isPipeRow(line)) {
      flushList()
      tableLines.push(line)
      continue
    }
    flushTable()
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
  flushTable()

  return <div className="space-y-2">{blocks}</div>
}
