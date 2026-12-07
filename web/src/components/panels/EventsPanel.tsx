import { useCallback, useEffect, useRef, useState } from 'react'
import type { EventSeverity } from '../../api/types'
import { useEventsInfinite } from '../../api/queries'
import {
  eventExplanation,
  formatEventDisplay,
  matchesEventFilter,
  type EventFilterId,
} from '../../lib/eventInfo'
import { formatDisplayDateTime, formatDisplayTime, formatEventKind } from '../../lib/format'
import { squawkCodeFromKind } from '../../lib/squawks'
import { AirportCode } from '../AirportCode'
import { HoverTip } from '../HoverTip'
import { SquawkCode } from '../SquawkCode'

const SEVERITY_STYLES: Record<EventSeverity, string> = {
  info: 'border-border-strong bg-surface/60 text-muted',
  warn: 'border-warn/35 bg-warn/12 text-warn',
  alert: 'border-alert/40 bg-alert/15 text-alert',
}

const FILTERS: { id: EventFilterId; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'go_around', label: 'Go-arounds' },
  { id: 'squawk', label: 'Squawks' },
  { id: 'anomaly', label: 'Anomalies' },
  { id: 'ops', label: 'Ops' },
]

/** Sparse categories are outnumbered by anomalies, so we scan a few pages gently to surface them. */
const SPARSE_FILTERS = new Set<EventFilterId>(['go_around', 'squawk', 'ops'])
const AUTO_SCAN_TARGET_MATCHES = 5
const AUTO_SCAN_MAX_TOTAL_PAGES = 5
const MANUAL_SCAN_MAX_PAGES = 5

interface EventsPanelProps {
  onLocate?: (lon: number, lat: number) => void
}

export function EventsPanel({ onLocate }: EventsPanelProps) {
  const {
    data,
    isPending,
    isError,
    isFetchNextPageError,
    refetch,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useEventsInfinite()
  const [filter, setFilter] = useState<EventFilterId>('all')
  const [isScanning, setIsScanning] = useState(false)
  const sentinelRef = useRef<HTMLDivElement>(null)
  const fetchingRef = useRef(isFetchingNextPage)
  const scanTokenRef = useRef(0)

  const pagesCount = data?.pages.length ?? 0
  const allEvents = data?.pages.flatMap((page) => page.events) ?? []
  const events = allEvents.filter((event) => matchesEventFilter(event.kind, filter))
  const isLoadingMore = isFetchingNextPage || isScanning

  useEffect(() => {
    fetchingRef.current = isLoadingMore
  }, [isLoadingMore])

  useEffect(() => {
    return () => {
      scanTokenRef.current += 1
    }
  }, [])

  /** Fetch up to `maxPages` sequentially under one steady loading state until `targetMatches` exist. */
  const scanForMatches = useCallback(
    async (targetFilter: EventFilterId, maxPages: number, targetMatches: number) => {
      const token = ++scanTokenRef.current
      fetchingRef.current = true
      setIsScanning(true)
      try {
        for (let step = 0; step < maxPages; step += 1) {
          if (scanTokenRef.current !== token) break
          const result = await fetchNextPage()
          if (scanTokenRef.current !== token) break
          if (!result || result.isError || !result.hasNextPage) break
          const loaded = result.data?.pages.flatMap((page) => page.events) ?? []
          const matched = loaded.filter((event) =>
            matchesEventFilter(event.kind, targetFilter),
          ).length
          if (matched >= targetMatches) break
        }
      } finally {
        if (scanTokenRef.current === token) {
          setIsScanning(false)
          fetchingRef.current = false
        }
      }
    },
    [fetchNextPage],
  )

  // Auto-load older pages on scroll only for the unfiltered feed.
  useEffect(() => {
    const node = sentinelRef.current
    if (
      !node ||
      filter !== 'all' ||
      !hasNextPage ||
      isFetchNextPageError ||
      typeof IntersectionObserver === 'undefined'
    ) {
      return
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting && !fetchingRef.current) {
          fetchingRef.current = true
          void fetchNextPage()
        }
      },
      { rootMargin: '200px' },
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [fetchNextPage, filter, hasNextPage, isFetchNextPageError])

  const handleFilterChange = (next: EventFilterId) => {
    scanTokenRef.current += 1
    fetchingRef.current = false
    setIsScanning(false)
    setFilter(next)

    // When switching to a sparse filter (go-arounds, squawks, ops), gently load up to 5 total
    // pages (500 events) until at least 5 matching items appear — steady state, no flicker.
    if (
      SPARSE_FILTERS.has(next) &&
      hasNextPage &&
      !isFetchNextPageError &&
      pagesCount < AUTO_SCAN_MAX_TOTAL_PAGES
    ) {
      const currentMatches = allEvents.filter((event) =>
        matchesEventFilter(event.kind, next),
      ).length
      if (currentMatches < AUTO_SCAN_TARGET_MATCHES) {
        void scanForMatches(next, AUTO_SCAN_MAX_TOTAL_PAGES - pagesCount, AUTO_SCAN_TARGET_MATCHES)
      }
    }
  }

  const handleLoadOlder = () => {
    if (fetchingRef.current) return
    if (SPARSE_FILTERS.has(filter)) {
      void scanForMatches(filter, MANUAL_SCAN_MAX_PAGES, events.length + 1)
    } else {
      void fetchNextPage()
    }
  }

  if (isPending && allEvents.length === 0) {
    return (
      <div className="space-y-2.5" aria-busy="true">
        <p className="animate-pulse text-xs text-muted">Loading events…</p>
        <div className="h-20 animate-pulse rounded-xl border border-border bg-bg/40" />
        <div className="h-20 animate-pulse rounded-xl border border-border bg-bg/40" />
        <div className="h-20 animate-pulse rounded-xl border border-border bg-bg/40" />
      </div>
    )
  }

  if (isError && allEvents.length === 0) {
    return (
      <div className="space-y-2.5 rounded-xl border border-warn/30 bg-warn/10 p-3.5 text-xs text-muted">
        <p className="text-warn">Could not load events.</p>
        <button
          type="button"
          onClick={() => void refetch()}
          className="rounded-lg border border-border-strong bg-panel px-2.5 py-1 text-xs font-medium text-text transition-colors hover:border-accent"
        >
          Retry
        </button>
      </div>
    )
  }

  return (
    <section className="space-y-3.5">
      <div className="flex items-baseline justify-between gap-2">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
            Events
          </p>
          <h2 className="mt-0.5 text-[15px] font-semibold tracking-tight text-text">Live feed</h2>
        </div>
        <span className="rounded-full border border-border bg-bg/60 px-2 py-0.5 font-mono text-[11px] text-muted tabular-nums">
          {filter === 'all' ? `${allEvents.length} loaded` : `${events.length}/${allEvents.length}`}
        </span>
      </div>

      <div
        className="flex flex-wrap gap-1.5"
        role="group"
        aria-label="Filter events by type"
      >
        {FILTERS.map((item) => {
          const active = filter === item.id
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => handleFilterChange(item.id)}
              aria-pressed={active}
              className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors active:scale-[0.98] ${
                active
                  ? 'border-accent/40 bg-accent/15 text-accent'
                  : 'border-border bg-bg/40 text-muted hover:border-border-strong hover:bg-surface/60 hover:text-text'
              }`}
            >
              {item.label}
            </button>
          )
        })}
      </div>

      {events.length === 0 ? (
        <div className="rounded-xl border border-border bg-bg/40 p-4 text-xs leading-relaxed text-muted">
          {allEvents.length === 0
            ? 'No events yet. Collection gaps appear here first.'
            : isLoadingMore
              ? 'Searching older events…'
              : 'No loaded events match this filter.'}
        </div>
      ) : (
        <ul className="space-y-2.5">
          {events.map((event) => {
            const squawk = squawkCodeFromKind(event.kind)
            const explanation = eventExplanation(event.kind)
            const hasLocation = event.lon !== null && event.lat !== null
            const kindLabel = formatEventKind(event.kind)
            const display = formatEventDisplay(event.kind, event.title)
            const isActiveAnomaly = display.anomalyState === 'active'
            const isResolvedAnomaly = display.anomalyState === 'resolved'

            const cardTone = isActiveAnomaly
              ? 'border-warn/25 bg-bg/60'
              : isResolvedAnomaly
                ? 'border-border bg-bg/30 opacity-85 hover:opacity-100'
                : event.severity === 'alert'
                  ? 'border-alert/30 bg-alert/[0.06]'
                  : 'border-border bg-bg/45'

            const hasMetadataPills = Boolean(
              display.h3Cell || display.sigma || event.icao24 || event.airport_icao,
            )

            return (
              <li
                key={event.event_id}
                className={`rounded-xl border p-3.5 transition-colors ${cardTone} ${
                  hasLocation && onLocate ? 'hover:border-border-strong hover:bg-surface/45' : ''
                }`}
              >
                <div className="flex items-center gap-2 text-[10px]">
                  {isActiveAnomaly ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-warn/35 bg-warn/12 px-2 py-0.5 font-medium text-warn">
                      <span className="h-1.5 w-1.5 rounded-full bg-warn" aria-hidden="true" />
                      Active
                    </span>
                  ) : isResolvedAnomaly ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-border-strong bg-surface/70 px-2 py-0.5 font-medium text-muted">
                      <span className="h-1.5 w-1.5 rounded-full bg-muted/70" aria-hidden="true" />
                      Resolved
                    </span>
                  ) : (
                    <span
                      className={`rounded-full border px-2 py-0.5 font-mono uppercase tracking-wider ${SEVERITY_STYLES[event.severity]}`}
                    >
                      {event.severity}
                    </span>
                  )}

                  <span className="min-w-0 truncate text-[11px] text-muted">
                    {squawk ? (
                      <>
                        squawk <SquawkCode code={squawk} />
                      </>
                    ) : explanation ? (
                      <HoverTip
                        title={explanation.title}
                        body={explanation.meaning}
                        detail={explanation.trigger}
                      >
                        {kindLabel}
                      </HoverTip>
                    ) : (
                      kindLabel
                    )}
                  </span>

                  <time
                    dateTime={event.ts}
                    title={formatDisplayTime(event.ts)}
                    className="ml-auto shrink-0 font-mono text-[10px] text-muted tabular-nums"
                  >
                    {formatDisplayDateTime(event.ts)}
                  </time>
                </div>

                {hasLocation && onLocate ? (
                  <button
                    type="button"
                    onClick={() => onLocate(event.lon!, event.lat!)}
                    className="group/loc mt-2 flex w-full items-start justify-between gap-2 text-left text-[13px] font-medium leading-snug text-text transition-colors hover:text-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                    aria-label={`Fly to ${display.headline}`}
                  >
                    <span>{display.headline}</span>
                    <svg
                      viewBox="0 0 16 16"
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted/60 transition-colors group-hover/loc:text-accent"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <circle cx="8" cy="8" r="3" />
                      <path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2" />
                    </svg>
                  </button>
                ) : (
                  <p className="mt-2 text-[13px] font-medium leading-snug text-text">
                    {display.headline}
                  </p>
                )}

                {hasMetadataPills ? (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-muted tabular-nums">
                    {display.sigma ? (
                      <span
                        className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium tabular-nums ${
                          isActiveAnomaly
                            ? 'border-warn/30 bg-warn/10 text-warn'
                            : 'border-border bg-surface/60 text-muted'
                        }`}
                      >
                        {display.sigma}
                      </span>
                    ) : null}
                    {display.h3Cell ? (
                      <span className="rounded-md border border-border bg-surface/50 px-1.5 py-0.5 text-[10px] text-muted tabular-nums">
                        H3 {display.h3Cell}
                      </span>
                    ) : null}
                    {event.icao24 ? (
                      <span className="rounded-md border border-border bg-surface/50 px-1.5 py-0.5 text-[10px] text-muted">
                        {event.icao24.toUpperCase()}
                      </span>
                    ) : null}
                    {event.airport_icao ? (
                      <span className="rounded-md border border-border bg-surface/50 px-1.5 py-0.5 text-[10px] text-muted">
                        <AirportCode icao={event.airport_icao} />
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </li>
            )
          })}
        </ul>
      )}

      <div ref={sentinelRef} className="h-px" aria-hidden="true" />
      {hasNextPage ? (
        <div className="space-y-1.5">
          {isFetchNextPageError ? (
            <p className="text-xs text-warn">Could not load older events.</p>
          ) : null}
          <button
            type="button"
            onClick={handleLoadOlder}
            disabled={isLoadingMore}
            className="w-full rounded-xl border border-border bg-bg/50 px-3 py-2 text-xs font-medium text-text transition-colors hover:border-accent/50 hover:bg-surface/60 active:scale-[0.99] disabled:opacity-50"
          >
            {isLoadingMore
              ? 'Loading older events…'
              : isFetchNextPageError
                ? 'Retry loading older events'
                : 'Load older events'}
          </button>
        </div>
      ) : (
        <p className="border-t border-border pt-2.5 text-center text-[11px] text-muted">
          End of feed.
        </p>
      )}
    </section>
  )
}
