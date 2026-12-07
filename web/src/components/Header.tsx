import { useStats } from '../api/queries'
import { useNow } from '../hooks/useNow'
import { EXPECTED_COLLECTORS, STALE_AFTER_SECONDS } from '../lib/config'
import { formatAge, formatCount, snapshotAgeSeconds } from '../lib/format'

export function Header() {
  const { data, isPending, isError } = useStats()
  const now = useNow()
  const age = snapshotAgeSeconds(data?.snapshot_time ?? null, now)
  const stale = age !== null && age > STALE_AFTER_SECONDS
  const healthy = Boolean(data && !stale && data.collectors_online > 0)

  return (
    <header className="glass-bar z-20 flex h-14 shrink-0 items-center justify-between gap-3 px-4 sm:px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-surface/70">
          <DiamondMark />
        </span>
        <span className="truncate text-sm font-semibold tracking-tight text-text sm:text-[15px]">
          Airspace Monitor
        </span>
      </div>

      <div className="flex items-center gap-2 whitespace-nowrap text-[11px] text-muted tabular-nums sm:gap-3 sm:text-xs">
        {isPending ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface/50 px-2.5 py-1 text-muted">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" aria-hidden="true" />
            <span className="animate-pulse">connecting…</span>
          </span>
        ) : null}
        {isError ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-warn/30 bg-warn/10 px-2.5 py-1 font-medium text-warn">
            <span className="h-1.5 w-1.5 rounded-full bg-warn" aria-hidden="true" />
            API offline
          </span>
        ) : null}
        {data ? (
          <div className="flex items-center gap-2.5 rounded-full border border-border bg-bg/50 px-3 py-1.5 sm:gap-3.5">
            <span className="inline-flex items-center gap-1.5">
              <span
                className={`h-1.5 w-1.5 rounded-full ${healthy ? 'bg-emerald-400' : 'bg-warn'}`}
                aria-hidden="true"
              />
              <span className="font-mono font-medium text-text tabular-nums">
                {formatCount(data.aircraft_now)}
              </span>
              <span className="text-muted">aircraft</span>
            </span>
            <span aria-hidden="true" className="h-3 w-px bg-border-strong" />
            <span
              title={stale ? 'No snapshot in the last 5 minutes' : undefined}
              className="inline-flex items-center gap-1"
            >
              <span className="text-muted">snapshot</span>{' '}
              <span className={`font-mono tabular-nums ${stale ? 'text-warn' : 'text-text'}`}>
                {formatAge(age)}
              </span>
            </span>
            <span aria-hidden="true" className="hidden h-3 w-px bg-border-strong sm:inline-block" />
            <span className="hidden items-center sm:inline-flex">
              <span
                className={`font-mono tabular-nums ${
                  data.collectors_online === 0 ? 'text-warn' : 'text-text'
                }`}
              >
                {data.collectors_online}
              </span>
              <span className="font-mono text-muted tabular-nums">
                /{EXPECTED_COLLECTORS}
              </span>{' '}
              <span className="ml-1 text-muted">collectors</span>
            </span>
          </div>
        ) : null}
      </div>
    </header>
  )
}

function DiamondMark() {
  return (
    <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true">
      <path d="M8 1l7 7-7 7-7-7z" fill="currentColor" />
    </svg>
  )
}
