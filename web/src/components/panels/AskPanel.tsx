import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { ApiError, postJson } from '../../api/client'
import type { ChatResponse } from '../../api/types'
import { SimpleMarkdown } from '../SimpleMarkdown'

const MAX_LENGTH = 500

const EXAMPLES = [
  'How many aircraft are airborne right now?',
  'Which airline has the most aircraft airborne?',
  'What is the current weather at LOWW, LZIB and LHBP?',
  'Were there any collection gaps or alerts in the last 24 hours?',
]

interface ChatTurn {
  id: number
  question: string
  response?: ChatResponse
  error?: string
}

function formatCell(value: string | number | boolean | null): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

export function AskPanel() {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const nextIdRef = useRef(1)
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (turns.length > 0 && typeof endRef.current?.scrollIntoView === 'function') {
      endRef.current.scrollIntoView({ behavior: 'smooth', block: 'end' })
    }
  }, [turns, loading])

  async function submitQuestion(text: string) {
    const trimmed = text.trim()
    if (!trimmed || loading) return
    const turnId = nextIdRef.current++
    setQuestion('')
    setLoading(true)
    setTurns((prev) => [...prev, { id: turnId, question: trimmed }])

    try {
      const response = await postJson<ChatResponse>('/chat', { question: trimmed })
      setTurns((prev) => prev.map((t) => (t.id === turnId ? { ...t, response } : t)))
    } catch (err) {
      let message = 'Could not reach the chat service.'
      if (err instanceof ApiError) {
        if (err.status === 429) {
          message = 'Busy, try again in a minute.'
        } else if (err.status === 503) {
          message = 'AI chat is not configured on this server yet.'
        } else {
          message = err.message
        }
      }
      setTurns((prev) => prev.map((t) => (t.id === turnId ? { ...t, error: message } : t)))
    } finally {
      setLoading(false)
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    void submitQuestion(question)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void submitQuestion(question)
    }
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col gap-3.5">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">Ask</p>
          <h2 className="mt-0.5 text-[15px] font-semibold tracking-tight text-text">
            Ask the airspace
          </h2>
          <p className="mt-0.5 text-xs leading-snug text-muted">
            Plain-English questions answered via guarded read-only SQL.
          </p>
        </div>
        {turns.length > 0 ? (
          <button
            type="button"
            disabled={loading}
            onClick={() => setTurns([])}
            className="shrink-0 rounded-lg border border-border bg-bg/50 px-2.5 py-1 text-[11px] font-medium text-muted transition-colors hover:border-border-strong hover:bg-surface/60 hover:text-text active:scale-[0.98] disabled:opacity-40"
          >
            New chat
          </button>
        ) : null}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pr-0.5">
        {turns.length === 0 ? (
          <div className="space-y-2.5 pt-1">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
              Try asking
            </p>
            <div className="flex flex-col gap-2" aria-label="Example questions">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  disabled={loading}
                  onClick={() => void submitQuestion(example)}
                  className="rounded-xl border border-border bg-bg/45 px-3.5 py-2.5 text-left text-xs leading-relaxed text-muted transition-colors hover:border-accent/40 hover:bg-surface/50 hover:text-text active:scale-[0.99] disabled:opacity-50"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        ) : (
          turns.map((turn) => (
            <div key={turn.id} className="space-y-2.5">
              <div className="flex justify-end">
                <p className="max-w-[88%] rounded-2xl rounded-br-sm border border-accent/30 bg-accent/12 px-3.5 py-2.5 text-xs leading-relaxed text-text">
                  {turn.question}
                </p>
              </div>

              {!turn.response && !turn.error ? (
                <div className="rounded-2xl rounded-bl-sm border border-border bg-bg/45 px-3.5 py-2.5 text-xs text-muted">
                  <span className="animate-pulse">Querying database…</span>
                </div>
              ) : null}

              {turn.error ? (
                <p
                  role="alert"
                  className="rounded-xl border border-warn/35 bg-warn/10 px-3.5 py-2.5 text-xs text-warn"
                >
                  {turn.error}
                </p>
              ) : null}

              {turn.response ? (
                <article className="space-y-3 rounded-2xl rounded-bl-sm border border-border bg-bg/45 p-3.5">
                  <SimpleMarkdown content={turn.response.answer_md} />

                  {turn.response.sql ? (
                    <details className="rounded-xl border border-border bg-bg/70">
                      <summary className="flex cursor-pointer items-center justify-between px-3 py-2 font-mono text-[10px] uppercase tracking-wider text-muted transition-colors hover:text-text tabular-nums">
                        <span>
                          Show SQL ({turn.response.rows.length}{' '}
                          {turn.response.rows.length === 1 ? 'row' : 'rows'})
                        </span>
                        <span className="normal-case">
                          {(turn.response.latency_ms / 1000).toFixed(1)} s
                        </span>
                      </summary>
                      <div className="space-y-2.5 border-t border-border p-3">
                        <pre className="overflow-x-auto font-mono text-[11px] leading-relaxed text-accent">
                          {turn.response.sql}
                        </pre>
                        {turn.response.columns.length > 0 && turn.response.rows.length > 0 ? (
                          <div className="max-h-48 overflow-auto rounded-lg border border-border">
                            <table className="w-full border-collapse text-left font-mono text-[11px] tabular-nums">
                              <thead className="sticky top-0 bg-panel text-[10px] uppercase text-muted">
                                <tr>
                                  {turn.response.columns.map((column) => (
                                    <th
                                      key={column}
                                      className="border-b border-border px-2.5 py-1.5 font-medium"
                                    >
                                      {column}
                                    </th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-border text-text">
                                {turn.response.rows.slice(0, 50).map((row, rowIdx) => (
                                  <tr key={rowIdx} className="hover:bg-surface/40">
                                    {row.map((cell, cellIdx) => (
                                      <td key={cellIdx} className="whitespace-nowrap px-2.5 py-1.5">
                                        {formatCell(cell)}
                                      </td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : null}
                      </div>
                    </details>
                  ) : (
                    <p className="text-right font-mono text-[10px] text-muted tabular-nums">
                      {(turn.response.latency_ms / 1000).toFixed(1)} s
                    </p>
                  )}
                </article>
              ) : null}
            </div>
          ))
        )}
        <div ref={endRef} />
      </div>

      <form onSubmit={handleSubmit} className="shrink-0 space-y-1.5 border-t border-border pt-3">
        <label htmlFor="ask-input" className="sr-only">
          Question
        </label>
        <div className="flex items-end gap-2">
          <textarea
            id="ask-input"
            rows={2}
            maxLength={MAX_LENGTH}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={handleKeyDown}
            disabled={loading}
            placeholder="Ask about live traffic, weather, arrivals…"
            className="min-w-0 flex-1 resize-none rounded-xl border border-border bg-bg/65 px-3 py-2 text-xs text-text placeholder:text-muted/70 transition-colors focus:border-accent/60 focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={loading || question.trim().length === 0}
            className="shrink-0 rounded-xl border border-accent/35 bg-accent/15 px-3.5 py-2 text-xs font-medium text-accent transition-colors hover:bg-accent/25 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {loading ? '…' : 'Ask'}
          </button>
        </div>
        <div className="flex items-center justify-between font-mono text-[10px] text-muted tabular-nums">
          <span>Enter to send · Shift+Enter for newline</span>
          <span>
            {question.length}/{MAX_LENGTH}
          </span>
        </div>
      </form>
    </section>
  )
}
