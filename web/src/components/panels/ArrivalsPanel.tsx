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
    <section className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 py-3">
      <p className="font-mono text-[9px] uppercase tracking-wider text-muted">Arrivals</p>
      <h2 className="mt-0.5 text-sm font-semibold">Arrival board</h2>
      <p className="mt-1 text-[11px] leading-snug text-muted">
        Estimated touchdown (p50 with p10–p90 range) for inbound flights; not a safety-of-flight
        time.
      </p>

      <div className="mt-3 flex gap-1" aria-label="Airports">
        {AIRPORTS.map((item) => {
          const info = resolveAirport(item.icao, data?.airports)
          return (
            <button
              key={item.icao}
              type="button"
              onClick={() => setAirport(item.icao)}
              aria-pressed={airport === item.icao}
              title={info ? `${item.icao} — ${info.name}` : item.icao}
              className={`rounded px-2 py-1 font-mono text-[11px] transition-colors ${
                airport === item.icao
                  ? 'bg-accent/15 text-accent'
                  : 'text-muted hover:bg-border/40 hover:text-text'
              }`}
            >
              {item.label}
            </button>
          )
        })}
      </div>

      <div className="mt-3 flex items-center justify-between border-t border-border pt-2 font-mono text-[10px] uppercase tracking-wider text-muted">
        <span>callsign · from</span>
        <span>eta (p10–p90) · dist</span>
      </div>

      {isPending ? <p className="py-3 text-center text-xs text-muted">Loading arrivals…</p> : null}
      {isError ? (
        <p className="py-3 text-center text-xs text-warn">Arrivals are unavailable right now.</p>
      ) : null}
      {!isPending && !isError && data?.flights.length === 0 ? (
        <p className="py-3 text-center text-xs text-muted">No inbound estimates yet.</p>
      ) : null}

      <ul className="mt-1 divide-y divide-border/70">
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
                <span className="block truncate font-mono text-xs text-text">{label}</span>
                <span className="block truncate font-mono text-[10px] text-muted" title={depTitle}>
                  {flight.dep_icao ?? '—'}
                  {depInfo?.iata ? ` (${depInfo.iata})` : ''} · {PHASE_LABEL[flight.phase]}
                </span>
              </span>
              <span className="text-right">
                <span className="block font-mono text-xs text-text">
                  {formatShortDisplayTime(flight.eta_p50)}
                  {countdown ? (
                    <span className="ml-1 text-[10px] text-accent">{countdown}</span>
                  ) : null}
                </span>
                <span className="block font-mono text-[10px] text-muted">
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
                  className="flex w-full items-center gap-2 py-2 text-left transition-colors hover:bg-border/25 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                >
                  {rowContent}
                </button>
              ) : (
                <div className="flex items-center gap-2 py-2">{rowContent}</div>
              )}
            </li>
          )
        })}
      </ul>

      {data ? (
        <p className="mt-auto pt-3 font-mono text-[9px] text-muted">
          UPDATED {formatDisplayDateTime(data.generated_at)}
        </p>
      ) : null}
    </section>
  )
}
