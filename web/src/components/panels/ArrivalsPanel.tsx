import { useState } from 'react'

import { useArrivals } from '../../api/queries'
import type { ArrivalPhase } from '../../api/types'
import { useNow } from '../../hooks/useNow'
import { formatAirportSubtitle, resolveAirport } from '../../lib/airports'
import {
  formatDisplayDateTime,
  formatEtaCountdown,
  formatShortDisplayTime,
  formatTimeRange,
} from '../../lib/format'

const AIRPORTS = [
  { icao: 'LOWW', label: 'VIE' },
  { icao: 'LZIB', label: 'BTS' },
  { icao: 'LHBP', label: 'BUD' },
] as const

const PHASE_LABEL: Record<ArrivalPhase, string> = {
  landed: 'landed',
  approach: 'approach',
  descent: 'descent',
  cruise: 'cruise',
}

interface ArrivalsPanelProps {
  onSelectAircraft?: (icao24: string) => void
}

export function ArrivalsPanel({ onSelectAircraft }: ArrivalsPanelProps) {
  const [airport, setAirport] = useState<string>('LOWW')
  const { data, isPending, isError } = useArrivals(airport)
  const now = useNow(15_000)

  return (
    <section className="flex min-h-0 flex-1 flex-col">
      <div>
        <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
          Arrivals
        </p>
        <h2 className="mt-0.5 text-[15px] font-semibold tracking-tight text-text">
          Arrival board
        </h2>
        <p className="mt-1 text-xs leading-snug text-muted">
          Estimated touchdown (p50 with p10–p90 range) for inbound flights; not a safety-of-flight
          time.
        </p>
      </div>

      <div
        className="mt-3.5 inline-flex w-fit gap-1 rounded-xl border border-border bg-bg/55 p-1"
        aria-label="Airports"
      >
        {AIRPORTS.map((item) => {
          const info = resolveAirport(item.icao, data?.airports)
          const active = airport === item.icao
          return (
            <button
              key={item.icao}
              type="button"
              onClick={() => setAirport(item.icao)}
              aria-pressed={active}
              title={info ? `${item.icao} — ${info.name}` : item.icao}
              className={`rounded-lg px-3 py-1 font-mono text-xs font-medium transition-colors active:scale-[0.98] ${
                active
                  ? 'bg-accent/15 text-accent'
                  : 'text-muted hover:bg-surface/60 hover:text-text'
              }`}
            >
              {item.label}
            </button>
          )
        })}
      </div>

      <div className="mt-3.5 flex items-center justify-between border-b border-border pb-2 font-mono text-[10px] uppercase tracking-wider text-muted">
        <span>callsign · from</span>
        <span>eta (p10–p90) · dist</span>
      </div>

      {isPending ? (
        <div className="mt-2 space-y-2">
          <p className="py-2 text-center text-xs text-muted">Loading arrivals…</p>
          <div className="h-12 animate-pulse rounded-xl border border-border bg-bg/40" />
          <div className="h-12 animate-pulse rounded-xl border border-border bg-bg/40" />
        </div>
      ) : null}
      {isError ? (
        <p className="mt-3 rounded-xl border border-warn/30 bg-warn/10 px-3 py-2.5 text-center text-xs text-warn">
          Arrivals are unavailable right now.
        </p>
      ) : null}
      {!isPending && !isError && data?.flights.length === 0 ? (
        <p className="mt-3 rounded-xl border border-border bg-bg/40 px-3 py-3 text-center text-xs text-muted">
          No inbound estimates yet.
        </p>
      ) : null}

      <ul className="mt-2 space-y-1.5">
        {data?.flights.map((flight) => {
          const label = flight.callsign ?? flight.icao24.toUpperCase()
          const range =
            flight.eta_p10 && flight.eta_p90
              ? formatTimeRange(flight.eta_p10, flight.eta_p90)
              : null
          const countdown =
            flight.phase === 'landed' ? null : formatEtaCountdown(flight.eta_p50, now)
          const depInfo = resolveAirport(flight.dep_icao, data.airports)
          const depTitle = depInfo
            ? `${flight.dep_icao} — ${depInfo.name}${formatAirportSubtitle(depInfo) ? ` (${formatAirportSubtitle(depInfo)})` : ''}`
            : undefined
          const rowContent = (
            <>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-mono text-xs font-medium text-text">
                  {label}
                </span>
                <span
                  className="mt-0.5 block truncate font-mono text-[10px] text-muted"
                  title={depTitle}
                >
                  {flight.dep_icao ?? '—'}
                  {depInfo?.iata ? ` (${depInfo.iata})` : ''} · {PHASE_LABEL[flight.phase]}
                </span>
              </span>
              <span className="text-right tabular-nums">
                <span className="block font-mono text-xs font-medium text-text">
                  {formatShortDisplayTime(flight.eta_p50)}
                  {countdown ? (
                    <span className="ml-1.5 rounded bg-accent/12 px-1 py-0.5 text-[10px] text-accent">
                      {countdown}
                    </span>
                  ) : null}
                </span>
                <span className="mt-0.5 block font-mono text-[10px] text-muted">
                  {range ? `${range} · ` : ''}
                  {Math.round(flight.distance_km)} km
                </span>
              </span>
            </>
          )
          return (
            <li key={`${flight.icao24}-${flight.eta_p50}`}>
              {onSelectAircraft ? (
                <button
                  type="button"
                  onClick={() => onSelectAircraft(flight.icao24)}
                  aria-label={`Select aircraft ${label}`}
                  className="flex w-full items-center gap-2 rounded-xl border border-border bg-bg/45 px-3 py-2.5 text-left transition-colors hover:border-border-strong hover:bg-surface/50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                >
                  {rowContent}
                </button>
              ) : (
                <div className="flex items-center gap-2 rounded-xl border border-border bg-bg/45 px-3 py-2.5">
                  {rowContent}
                </div>
              )}
            </li>
          )
        })}
      </ul>

      {data ? (
        <p className="mt-auto pt-3 font-mono text-[10px] text-muted tabular-nums">
          UPDATED {formatDisplayDateTime(data.generated_at)}
        </p>
      ) : null}
    </section>
  )
}
