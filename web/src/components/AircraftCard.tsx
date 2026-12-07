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
      className="glass-panel absolute left-3 top-14 z-30 max-h-[calc(100%-4.5rem)] w-80 max-w-[calc(100%-1.5rem)] overflow-y-auto rounded-xl p-3.5"
    >
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="truncate font-mono text-lg font-semibold leading-tight tracking-tight text-text">
            {callsign}
          </h2>
          <p className="mt-0.5 font-mono text-[10px] uppercase tracking-wider text-muted tabular-nums">
            {aircraft.icao24}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close aircraft card"
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-transparent text-muted transition-colors hover:border-border hover:bg-surface/80 hover:text-text active:scale-95"
        >
          <svg
            viewBox="0 0 16 16"
            className="h-3.5 w-3.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M4 4l8 8M12 4l-8 8" />
          </svg>
        </button>
      </header>

      <p className="mt-1.5 truncate text-xs text-muted">
        {meta || (isPending ? 'Loading details…' : 'No type/registration data yet')}
      </p>

      <dl className="mt-3 grid grid-cols-3 gap-2 rounded-lg border border-border bg-bg/50 p-2.5">
        <div>
          <dt className="text-[10px] font-medium uppercase tracking-wider text-muted">Altitude</dt>
          <dd className="mt-0.5 font-mono text-xs font-medium text-text tabular-nums">
            {formatAltitude(state?.alt_m ?? aircraft.alt_m)}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] font-medium uppercase tracking-wider text-muted">Speed</dt>
          <dd className="mt-0.5 font-mono text-xs font-medium text-text tabular-nums">
            {formatSpeed(state?.vel_ms ?? aircraft.vel_ms)}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] font-medium uppercase tracking-wider text-muted">V/S</dt>
          <dd className="mt-0.5 font-mono text-xs font-medium text-text tabular-nums">
            {formatVerticalRate(state?.vrate_ms ?? aircraft.vrate_ms)}
          </dd>
        </div>
      </dl>

      {data?.flight?.dep_icao ? (
        <p className="mt-2.5 text-xs text-muted">
          From{' '}
          <AirportCode
            icao={data.flight.dep_icao}
            airports={data.airports}
            showIndicator
            className="font-medium text-text"
          />
        </p>
      ) : null}

      <div className="mt-3 space-y-3 border-t border-border pt-3">
        <div>
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">
              Likely destination
            </p>
            {data?.destination ? (
              <HoverTip
                title="Likely destination (estimate)"
                body="Inferred purely from historical callsign-to-destination frequencies over the last 28 days (no position/heading check yet), so rare or reused callsigns can show 100% for a different route."
                detail="Hover any airport code to see its full name and country."
                detailLabel="Tip"
                width={264}
                className="font-mono text-[10px] uppercase tracking-wider text-muted"
              >
                estimate
              </HoverTip>
            ) : null}
          </div>
          {data?.destination ? (
            <>
              <ul className="mt-2 space-y-1.5">
                {data.destination.candidates.slice(0, 3).map((candidate) => (
                  <li key={candidate.icao} className="flex items-center gap-2 text-xs">
                    <span className="w-14 shrink-0">
                      <AirportCode
                        icao={candidate.icao}
                        airports={data.airports}
                        showIndicator
                        className="text-text"
                      />
                    </span>
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface">
                      <span
                        className="block h-full rounded-full bg-accent"
                        style={{ width: `${Math.round(candidate.p * 100)}%` }}
                      />
                    </span>
                    <span className="w-9 text-right font-mono text-[11px] text-muted tabular-nums">
                      {Math.round(candidate.p * 100)}%
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-1.5 text-[11px] leading-snug text-muted/85">
                Based on 28-day callsign history only (no heading check).
              </p>
            </>
          ) : (
            <p className="mt-1 text-xs text-muted">
              {data ? 'No route history for this callsign' : 'Estimate unavailable'}
            </p>
          )}
        </div>

        <div className="border-t border-border pt-3">
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">ETA</p>
          {data?.eta ? (
            <div className="mt-1 space-y-1 text-xs text-text tabular-nums">
              <p className="flex flex-wrap items-baseline gap-x-1.5">
                <span className="text-muted">If inbound to</span>
                <AirportCode
                  icao={data.eta.airport_icao}
                  airports={data.airports}
                  showIndicator
                  className="font-medium text-text"
                />
                <span className="text-muted">:</span>
                <span className="font-mono font-medium">{formatShortDisplayTime(data.eta.p50)}</span>
                {etaCountdown ? (
                  <span className="rounded-md bg-accent/12 px-1.5 py-0.5 font-mono text-[10px] font-medium text-accent">
                    {etaCountdown}
                  </span>
                ) : null}
              </p>
              <p className="font-mono text-[11px] text-muted tabular-nums">
                range {formatTimeRange(data.eta.p10, data.eta.p90)} ·{' '}
                <HoverTip
                  title="Arrival time estimate (p50 & p10–p90)"
                  body="Predicted by a conformal-calibrated LightGBM model for inbound approaches to VIE, BTS, and BUD. 80% of landings fall inside the p10–p90 range."
                  detail="Computed for aircraft within 150 km, pointed within 30° of the airport, descending or below 7,000 m, and above the approach altitude floor beyond 50 km."
                  width={264}
                  className="text-[11px] text-muted"
                >
                  estimate
                </HoverTip>
              </p>
            </div>
          ) : (
            <p className="mt-1 text-xs text-muted">
              {data ? 'No ETA — not an inbound candidate' : '—'}
            </p>
          )}
        </div>
      </div>

      {isError ? (
        <p className="mt-3 rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-1.5 text-[11px] text-warn">
          Details unavailable; showing the last snapshot.
        </p>
      ) : null}
    </section>
  )
}
