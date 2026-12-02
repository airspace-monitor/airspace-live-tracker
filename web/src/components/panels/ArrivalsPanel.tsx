import { useState } from 'react'

import { useArrivals } from '../../api/queries'
import type { ArrivalPhase } from '../../api/types'
import { formatDisplayTime } from '../../lib/format'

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

export function ArrivalsPanel() {
  const [airport, setAirport] = useState<string>('LOWW')
  const { data, isPending, isError } = useArrivals(airport)

  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 py-3">
      <p className="font-mono text-[9px] uppercase tracking-wider text-muted">Arrivals</p>
      <h2 className="mt-0.5 text-sm font-semibold">Arrival board</h2>
      <p className="mt-1 text-[11px] leading-snug text-muted">
        Estimated touchdown for inbound flights. The time is a p50 estimate; it is not a
        safety-of-flight time.
      </p>

      <div className="mt-3 flex gap-1" aria-label="Airports">
        {AIRPORTS.map((item) => (
          <button
            key={item.icao}
            type="button"
            onClick={() => setAirport(item.icao)}
            aria-pressed={airport === item.icao}
            className={`rounded px-2 py-1 font-mono text-[11px] transition-colors ${
              airport === item.icao
                ? 'bg-accent/15 text-accent'
                : 'text-muted hover:bg-border/40 hover:text-text'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="mt-3 flex items-center justify-between border-t border-border pt-2 font-mono text-[10px] uppercase tracking-wider text-muted">
        <span>callsign · from</span>
        <span>eta · distance</span>
      </div>

      {isPending ? <p className="py-3 text-center text-xs text-muted">Loading arrivals…</p> : null}
      {isError ? (
        <p className="py-3 text-center text-xs text-warn">Arrivals are unavailable right now.</p>
      ) : null}
      {!isPending && !isError && data?.flights.length === 0 ? (
        <p className="py-3 text-center text-xs text-muted">No inbound estimates yet.</p>
      ) : null}

      <ul className="mt-1 divide-y divide-border/70">
        {data?.flights.map((flight) => (
          <li key={`${flight.icao24}-${flight.eta_p50}`} className="flex items-center gap-2 py-2">
            <span className="min-w-0 flex-1">
              <span className="block truncate font-mono text-xs text-text">
                {flight.callsign ?? flight.icao24.toUpperCase()}
              </span>
              <span className="block truncate font-mono text-[10px] text-muted">
                {flight.dep_icao ?? '—'} · {PHASE_LABEL[flight.phase]}
              </span>
            </span>
            <span className="text-right">
              <span className="block font-mono text-xs text-text">{formatDisplayTime(flight.eta_p50)}</span>
              <span className="block font-mono text-[10px] text-muted">
                {Math.round(flight.distance_km)} km
              </span>
            </span>
          </li>
        ))}
      </ul>

      {data ? (
        <p className="mt-auto pt-3 font-mono text-[9px] uppercase tracking-wider text-muted">
          updated {formatDisplayTime(data.generated_at)}
        </p>
      ) : null}
    </section>
  )
}
