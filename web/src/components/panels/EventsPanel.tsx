import { useCallback, useEffect, useRef, useState } from 'react'
import type { EventSeverity } from '../../api/types'
import { useEventsInfinite } from '../../api/queries'
import { eventExplanation, matchesEventFilter, type EventFilterId } from '../../lib/eventInfo'
import { formatDisplayDateTime, formatDisplayTime, formatEventKind } from '../../lib/format'
import { squawkCodeFromKind } from '../../lib/squawks'
import { AirportCode } from '../AirportCode'
import { HoverTip } from '../HoverTip'
import { SquawkCode } from '../SquawkCode'

const SEVERITY_STYLES: Record<EventSeverity, string> = {
  info: 'border-border text-muted',
  warn: 'border-warn/40 text-warn',
  alert: 'border-alert/40 text-alert',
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
    return <p className="animate-pulse text-sm text-muted">Loading events…</p>
  }

  if (isError && allEvents.length === 0) {
    return (
      <div className="space-y-2 text-sm text-muted">
        <p>Could not load events.</p>
        <button
          type="button"
          onClick={() => void refetch()}
          className="rounded border border-border px-2 py-1 text-xs text-text hover:border-accent"
        >
          Retry
        </button>
      </div>
    )
  }

  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-accent">Events</p>
          <h2 className="text-base font-semibold">Live feed</h2>
        </div>
        <span className="font-mono text-[11px] text-muted">
          {filter === 'all' ? `${allEvents.length} loaded` : `${events.length}/${allEvents.length}`}
        </span>
      </div>

      <div className="flex flex-wrap gap-1" role="group" aria-label="Filter events by type">
        {FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => handleFilterChange(item.id)}
            aria-pressed={filter === item.id}
            className={`rounded px-2 py-0.5 font-mono text-[10px] transition-colors ${
              filter === item.id
                ? 'bg-accent/15 text-accent'
                : 'text-muted hover:bg-border/40 hover:text-text'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {events.length === 0 ? (
        <p className="text-sm text-muted">
          {allEvents.length === 0
            ? 'No events yet. Collection gaps appear here first.'
            : isLoadingMore
              ? 'Searching older events…'
              : 'No loaded events match this filter.'}
        </p>
      ) : (
        <ul className="divide-y divide-border">
          {events.map((event) => {
            const squawk = squawkCodeFromKind(event.kind)
            const explanation = eventExplanation(event.kind)
            const hasLocation = event.lon !== null && event.lat !== null
            const kindLabel = formatEventKind(event.kind)

            return (
              <li key={event.event_id} className="py-2.5">
                <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider">
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono ${SEVERITY_STYLES[event.severity]}`}
                  >
                    {event.severity}
                  </span>
                  <span className="min-w-0 text-muted">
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
                    className="ml-auto shrink-0 font-mono normal-case text-muted"
                  >
                    {formatDisplayDateTime(event.ts)}
                  </time>
                </div>
                {hasLocation && onLocate ? (
                  <button
                    type="button"
                    onClick={() => onLocate(event.lon!, event.lat!)}
                    className="mt-1 block w-full text-left text-sm leading-snug hover:text-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                    aria-label={`Fly to ${event.title}`}
                  >
                    {event.title}
                  </button>
                ) : (
                  <p className="mt-1 text-sm leading-snug">{event.title}</p>
                )}
                {event.icao24 || event.airport_icao ? (
                  <p className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-muted">
                    {event.icao24 ? <span>{event.icao24.toUpperCase()}</span> : null}
                    {event.icao24 && event.airport_icao ? <span aria-hidden="true">·</span> : null}
                    {event.airport_icao ? <AirportCode icao={event.airport_icao} /> : null}
                  </p>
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
            <p className="text-xs text-muted">Could not load older events.</p>
          ) : null}
          <button
            type="button"
            onClick={handleLoadOlder}
            disabled={isLoadingMore}
            className="w-full rounded border border-border px-2 py-1.5 text-xs text-text hover:border-accent disabled:opacity-50"
          >
            {isLoadingMore
              ? 'Loading older events…'
              : isFetchNextPageError
                ? 'Retry loading older events'
                : 'Load older events'}
          </button>
        </div>
      ) : (
        <p className="border-t border-border pt-2 text-[11px] text-muted">End of feed.</p>
      )}
    </section>
  )
}
