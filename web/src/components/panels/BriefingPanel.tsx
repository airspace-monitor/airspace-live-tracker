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
  return minutes > 0
    ? `next in ${minutes}m ${seconds.toString().padStart(2, '0')}s`
    : `next in ${seconds}s`
}

export function BriefingPanel() {
  const { data, isPending, isError, error, refetch } = useBriefing()
  const now = useNow()

  const isEmpty = isError && error instanceof ApiError && error.status === 404

  return (
    <section className="flex min-h-0 flex-1 flex-col space-y-3.5">
      <div>
        <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
          Briefing
        </p>
        <h2 className="mt-0.5 text-[15px] font-semibold tracking-tight text-text">
          AI airspace briefing
        </h2>
      </div>

      {isPending ? (
        <div className="space-y-2.5 rounded-xl border border-border bg-bg/45 p-3.5">
          <p className="animate-pulse text-xs text-muted">Loading latest briefing…</p>
          <div className="h-3 w-3/4 animate-pulse rounded bg-surface/70" />
          <div className="h-3 w-full animate-pulse rounded bg-surface/50" />
          <div className="h-3 w-5/6 animate-pulse rounded bg-surface/50" />
        </div>
      ) : null}

      {isEmpty ? (
        <div className="space-y-2 rounded-xl border border-border bg-bg/45 p-3.5 text-xs leading-relaxed text-muted">
          <p className="font-medium text-text">No briefing generated yet.</p>
          <p>
            Briefings regenerate every hour from grounded database facts and are published only
            after passing the deterministic number check.
          </p>
        </div>
      ) : null}

      {isError && !isEmpty ? (
        <div className="space-y-2.5 rounded-xl border border-warn/30 bg-warn/10 p-3.5 text-xs text-muted">
          <p className="text-warn">Could not load the latest briefing.</p>
          <button
            type="button"
            onClick={() => void refetch()}
            className="rounded-lg border border-border-strong bg-panel px-2.5 py-1 text-xs font-medium text-text transition-colors hover:border-accent"
          >
            Retry
          </button>
        </div>
      ) : null}

      {data ? (
        <article className="space-y-3.5 rounded-xl border border-border bg-bg/45 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5 font-mono text-[10px] text-muted tabular-nums">
            <span>
              generated {formatDisplayDateTime(data.generated_at)} · {data.model}
            </span>
            <span className="rounded-full border border-accent/25 bg-accent/10 px-2 py-0.5 text-accent">
              {formatCountdown(data.next_at, now)}
            </span>
          </div>

          <SimpleMarkdown content={data.content_md} />

          <p className="flex items-center gap-1.5 border-t border-border pt-2.5 font-mono text-[10px] uppercase tracking-wider text-muted">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
            Grounded in database facts · number check passed
          </p>
        </article>
      ) : null}
    </section>
  )
}
