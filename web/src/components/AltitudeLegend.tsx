import { ALTITUDE_BANDS } from '../lib/altitude'

export function AltitudeLegend() {
  return (
    <div
      className="glass-panel absolute bottom-3 right-3 z-20 hidden rounded-xl px-3.5 py-3 text-[11px] text-muted lg:block"
      aria-label="Altitude bands"
    >
      <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-text/90">
        Altitude
      </p>
      <ul className="space-y-1.5">
        {ALTITUDE_BANDS.map((band) => (
          <li key={band.label} className="flex items-center gap-2.5">
            <span
              className="h-2 w-2 shrink-0 rounded-full ring-1 ring-white/15"
              style={{ backgroundColor: band.hex }}
              aria-hidden="true"
            />
            <span className="font-mono text-[11px] text-muted tabular-nums">{band.label}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
