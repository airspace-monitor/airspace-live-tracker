import { useState, type FormEvent } from 'react'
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

function formatCell(value: string | number | boolean | null): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

export function AskPanel() {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [result, setResult] = useState<ChatResponse | null>(null)

  async function submitQuestion(text: string) {
    const trimmed = text.trim()
    if (!trimmed || loading) return
    setQuestion(trimmed)
    setLoading(true)
    setErrorMsg(null)
    try {
      const response = await postJson<ChatResponse>('/chat', { question: trimmed })
      setResult(response)
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 429) {
          setErrorMsg('Limit reached, try again later')
        } else if (err.status === 503) {
          setErrorMsg('AI chat is not configured on this server yet.')
        } else {
          setErrorMsg(err.message)
        }
      } else {
        setErrorMsg('Could not reach the chat service.')
      }
    } finally {
      setLoading(false)
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    void submitQuestion(question)
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col space-y-3">
      <div>
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-accent">Ask</p>
        <h2 className="text-base font-semibold">Ask the airspace</h2>
        <p className="mt-0.5 text-[11px] leading-snug text-muted">
          Plain-English questions answered via guarded read-only SQL against curated views.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-2">
        <label htmlFor="ask-input" className="sr-only">
          Question
        </label>
        <textarea
          id="ask-input"
          rows={2}
          maxLength={MAX_LENGTH}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          disabled={loading}
          placeholder="Which airline had the most arrivals into Vienna yesterday?"
          className="w-full resize-none rounded-md border border-border bg-bg/60 px-3 py-2 text-xs text-text placeholder:text-muted/70 focus:border-accent focus:outline-none disabled:opacity-60"
        />
        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[10px] text-muted">
            {question.length}/{MAX_LENGTH}
          </span>
          <button
            type="submit"
            disabled={loading || question.trim().length === 0}
            className="rounded-md bg-accent/15 px-3 py-1 font-mono text-[11px] text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {loading ? 'Querying…' : 'Ask'}
          </button>
        </div>
      </form>

      <div className="flex flex-wrap gap-1.5" aria-label="Example questions">
        {EXAMPLES.map((example) => (
          <button
            key={example}
            type="button"
            disabled={loading}
            onClick={() => void submitQuestion(example)}
            className="rounded-full border border-border px-2.5 py-1 text-left text-[11px] text-muted transition-colors hover:border-accent hover:text-text disabled:opacity-50"
          >
            {example}
          </button>
        ))}
      </div>

      {errorMsg ? (
        <p role="alert" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
          {errorMsg}
        </p>
      ) : null}

      {result ? (
        <article className="space-y-3 rounded-lg border border-border bg-bg/40 p-3">
          <div className="flex items-center justify-between border-b border-border pb-1.5 font-mono text-[10px] text-muted">
            <span>Answer</span>
            <span>{(result.latency_ms / 1000).toFixed(1)} s</span>
          </div>

          <SimpleMarkdown content={result.answer_md} />

          {result.sql ? (
            <details className="rounded border border-border bg-bg/60">
              <summary className="cursor-pointer px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-wider text-muted hover:text-text">
                Show SQL ({result.rows.length} {result.rows.length === 1 ? 'row' : 'rows'})
              </summary>
              <pre className="overflow-x-auto border-t border-border p-2.5 font-mono text-[11px] leading-relaxed text-accent">
                {result.sql}
              </pre>
            </details>
          ) : null}

          {result.columns.length > 0 && result.rows.length > 0 ? (
            <div className="max-h-56 overflow-auto rounded border border-border">
              <table className="w-full border-collapse text-left font-mono text-[11px]">
                <thead className="sticky top-0 bg-panel text-[10px] uppercase text-muted">
                  <tr>
                    {result.columns.map((column) => (
                      <th key={column} className="border-b border-border px-2 py-1.5 font-medium">
                        {column}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60 text-text">
                  {result.rows.slice(0, 50).map((row, rowIdx) => (
                    <tr key={rowIdx}>
                      {row.map((cell, cellIdx) => (
                        <td key={cellIdx} className="whitespace-nowrap px-2 py-1">
                          {formatCell(cell)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </article>
      ) : null}
    </section>
  )
}
