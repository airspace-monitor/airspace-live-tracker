import { ApiError } from '../../api/client'
import { useBriefing } from '../../api/queries'
import { useNow } from '../../hooks/useNow'
import { formatDisplayDateTime } from '../../lib/format'
import { SimpleMarkdown } from '../SimpleMarkdown'

function formatCountdown(nextAt: string, nowMs: number): string {
  const remainingSec = Math.max(0, Math.floor((Date.parse(nextAt) - nowMs) / 1000))
  if (!Number.isFinite(remainingSec) || remainingSec <= 0) return 'refreshing soon'
  const minutes = Math.floor(remainingSec / 60)
  const seconds = remainingSec % 60
  return minutes > 0 ? `next in ${minutes}m ${seconds.toString().padStart(2, '0')}s` : `next in ${seconds}s`
}

export function BriefingPanel() {
  const { data, isPending, isError, error, refetch } = useBriefing()
  const now = useNow()

  const isEmpty = isError && error instanceof ApiError && error.status === 404

  return (
    <section className="flex min-h-0 flex-1 flex-col space-y-3">
      <div>
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-accent">Briefing</p>
        <h2 className="text-base font-semibold">AI airspace briefing</h2>
      </div>

      {isPending ? (
        <p className="animate-pulse text-xs text-muted">Loading latest briefing…</p>
      ) : null}

      {isEmpty ? (
        <div className="space-y-2 rounded-lg border border-border bg-bg/40 p-3 text-xs leading-relaxed text-muted">
          <p className="text-text">No briefing generated yet.</p>
          <p>
            Briefings regenerate every 30 minutes from grounded database facts and are published
            only after passing the deterministic number check.
          </p>
        </div>
      ) : null}

      {isError && !isEmpty ? (
        <div className="space-y-2 text-xs text-muted">
          <p className="text-warn">Could not load the latest briefing.</p>
          <button
            type="button"
            onClick={() => void refetch()}
            className="rounded border border-border px-2 py-1 text-xs text-text hover:border-accent"
          >
            Retry
          </button>
        </div>
      ) : null}

      {data ? (
        <article className="space-y-3 rounded-lg border border-border bg-bg/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2 font-mono text-[10px] text-muted">
            <span>
              generated {formatDisplayDateTime(data.generated_at)} · {data.model}
            </span>
            <span className="text-accent">{formatCountdown(data.next_at, now)}</span>
          </div>

          <SimpleMarkdown content={data.content_md} />

          <p className="border-t border-border pt-2 font-mono text-[9px] uppercase tracking-wider text-muted">
            Grounded in database facts · number check passed
          </p>
        </article>
      ) : null}
    </section>
  )
}
