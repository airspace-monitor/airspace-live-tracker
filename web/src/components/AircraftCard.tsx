import { useAircraft } from '../api/queries'
import { useNow } from '../hooks/useNow'
import type { Aircraft } from '../lib/aircraft'
import {
  formatAltitude,
  formatEtaCountdown,
  formatShortDisplayTime,
  formatSpeed,
  formatTimeRange,
  formatVerticalRate,
} from '../lib/format'
import { AirportCode } from './AirportCode'
import { HoverTip } from './HoverTip'

interface AircraftCardProps {
  aircraft: Aircraft
  onClose: () => void
}

export function AircraftCard({ aircraft, onClose }: AircraftCardProps) {
  const { data, isPending, isError } = useAircraft(aircraft.icao24)
  const now = useNow(15_000)
  const state = data?.last_state
  const callsign = data?.callsign ?? aircraft.callsign ?? aircraft.icao24.toUpperCase()
  const meta = [data?.typecode, data?.registration, data?.airline ?? data?.operator]
    .filter(Boolean)
    .join(' · ')
  const etaCountdown = data?.eta ? formatEtaCountdown(data.eta.p50, now) : null

  return (
    <section
      aria-label={`Aircraft ${callsign}`}
      className="absolute left-3 top-12 z-30 max-h-[calc(100%-4rem)] w-72 max-w-[calc(100%-1.5rem)] overflow-y-auto rounded-lg border border-border bg-panel p-3 shadow-2xl"
    >
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="truncate font-mono text-lg font-semibold leading-tight">{callsign}</h2>
          <p className="font-mono text-[10px] uppercase tracking-wider text-muted">
            {aircraft.icao24}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close aircraft card"
          className="rounded p-1 text-muted hover:bg-border/40 hover:text-text"
        >
          ✕
        </button>
      </header>

      <p className="mt-1.5 truncate text-[11px] text-muted">
        {meta || (isPending ? 'Loading details…' : 'No type/registration data yet')}
      </p>

      <dl className="mt-3 grid grid-cols-3 gap-2 border-t border-border pt-2">
        <div>
          <dt className="font-mono text-[9px] uppercase tracking-wider text-muted">Altitude</dt>
          <dd className="mt-0.5 font-mono text-xs text-text">
            {formatAltitude(state?.alt_m ?? aircraft.alt_m)}
          </dd>
        </div>
        <div>
          <dt className="font-mono text-[9px] uppercase tracking-wider text-muted">Speed</dt>
          <dd className="mt-0.5 font-mono text-xs text-text">
            {formatSpeed(state?.vel_ms ?? aircraft.vel_ms)}
          </dd>
        </div>
        <div>
          <dt className="font-mono text-[9px] uppercase tracking-wider text-muted">V/S</dt>
          <dd className="mt-0.5 font-mono text-xs text-text">
            {formatVerticalRate(state?.vrate_ms ?? aircraft.vrate_ms)}
          </dd>
        </div>
      </dl>

      {data?.flight?.dep_icao ? (
        <p className="mt-2 text-[11px] text-muted">
          From{' '}
          <AirportCode
            icao={data.flight.dep_icao}
            airports={data.airports}
            showIndicator
            className="text-text"
          />
        </p>
      ) : null}

      <div className="mt-3 space-y-2 border-t border-border pt-2">
        <div>
          <div className="flex items-baseline justify-between gap-2">
            <p className="font-mono text-[9px] uppercase tracking-wider text-muted">
              Likely destination
            </p>
            {data?.destination ? (
              <HoverTip
                title="Likely destination (estimate)"
                body="Inferred purely from historical callsign-to-destination frequencies over the last 28 days (no position/heading check yet), so rare or reused callsigns can show 100% for a different route."
                detail="Hover any airport code to see its full name and country."
                detailLabel="Tip"
                width={264}
                className="font-mono text-[9px] uppercase tracking-wider text-muted"
              >
                estimate
              </HoverTip>
            ) : null}
          </div>
          {data?.destination ? (
            <>
              <ul className="mt-1 space-y-1">
                {data.destination.candidates.slice(0, 3).map((candidate) => (
                  <li key={candidate.icao} className="flex items-center gap-2 text-[11px]">
                    <span className="w-14 shrink-0">
                      <AirportCode
                        icao={candidate.icao}
                        airports={data.airports}
                        showIndicator
                        className="text-text"
                      />
                    </span>
                    <span className="h-1 flex-1 overflow-hidden rounded-full bg-border">
                      <span
                        className="block h-full rounded-full bg-accent"
                        style={{ width: `${Math.round(candidate.p * 100)}%` }}
                      />
                    </span>
                    <span className="w-8 text-right font-mono text-[10px] text-muted">
                      {Math.round(candidate.p * 100)}%
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-[10px] leading-snug text-muted">
                Based on 28-day callsign history only (no heading check).
              </p>
            </>
          ) : (
            <p className="mt-0.5 text-[11px] text-muted">
              {data ? 'No route history for this callsign' : 'Estimate unavailable'}
            </p>
          )}
        </div>

        <div>
          <p className="font-mono text-[9px] uppercase tracking-wider text-muted">ETA</p>
          {data?.eta ? (
            <div className="mt-0.5 font-mono text-[11px] text-text">
              <p className="flex flex-wrap items-baseline gap-x-1">
                <span className="text-muted">If inbound to</span>
                <AirportCode
                  icao={data.eta.airport_icao}
                  airports={data.airports}
                  showIndicator
                  className="text-text"
                />
                <span className="text-muted">:</span>
                <span>{formatShortDisplayTime(data.eta.p50)}</span>
                {etaCountdown ? <span className="text-[10px] text-accent">{etaCountdown}</span> : null}
              </p>
              <p className="text-[10px] text-muted">
                range {formatTimeRange(data.eta.p10, data.eta.p90)} ·{' '}
                <HoverTip
                  title="Arrival time estimate (p50 & p10–p90)"
                  body="Predicted by a conformal-calibrated LightGBM model for inbound approaches to VIE, BTS, and BUD. 80% of landings fall inside the p10–p90 range."
                  detail="Computed for aircraft within 150 km, pointed within 30° of the airport, descending or below 7,000 m, and above the approach altitude floor beyond 50 km."
                  width={264}
                  className="text-[10px] text-muted"
                >
                  estimate
                </HoverTip>
              </p>
            </div>
          ) : (
            <p className="mt-0.5 text-[11px] text-muted">
              {data ? 'No ETA — not an inbound candidate' : '—'}
            </p>
          )}
        </div>
      </div>

      {isError ? (
        <p className="mt-2 text-[10px] text-warn">
          Details unavailable; showing the last snapshot.
        </p>
      ) : null}
    </section>
  )
}
