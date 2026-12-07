import type { AnomalyBucket } from '../api/types'

interface AnomalyLegendProps {
  data: AnomalyBucket | undefined
  visible: boolean
}

export function AnomalyLegend({ data, visible }: AnomalyLegendProps) {
  if (!visible) return null
  return (
    <div className="glass-panel pointer-events-none absolute bottom-3 left-3 z-20 rounded-xl px-3.5 py-3 text-[11px] text-muted">
      <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-text/90">
        Unusual traffic
      </p>
      <div className="space-y-1.5">
        <p className="flex items-center gap-2">
          <span
            className="inline-block h-2 w-2 shrink-0 rounded-full bg-anom-high ring-1 ring-white/15"
            aria-hidden="true"
          />
          <span>More than usual</span>
        </p>
        <p className="flex items-center gap-2">
          <span
            className="inline-block h-2 w-2 shrink-0 rounded-full bg-anom-low ring-1 ring-white/15"
            aria-hidden="true"
          />
          <span>Less than usual</span>
        </p>
      </div>
      {data?.baseline_kind === 'cold_start' ? (
        <p className="mt-2 border-t border-border pt-1.5 font-mono text-[10px] uppercase tracking-wider text-warn">
          baseline warming up
        </p>
      ) : null}
    </div>
  )
}
