import type { AnomalyBucket } from '../api/types'

interface AnomalyLegendProps {
  data: AnomalyBucket | undefined
  visible: boolean
}

export function AnomalyLegend({ data, visible }: AnomalyLegendProps) {
  if (!visible) return null
  return (
    <div className="pointer-events-none absolute bottom-3 left-3 z-20 rounded border border-border bg-panel/95 px-2 py-1.5 font-mono text-[9px] uppercase tracking-wider text-muted shadow-lg">
      <p className="mb-1 text-text">Unusual traffic</p>
      <p className="flex items-center gap-1">
        <span className="inline-block h-2 w-2 rounded-sm bg-[#d64545]" /> more than usual
      </p>
      <p className="flex items-center gap-1">
        <span className="inline-block h-2 w-2 rounded-sm bg-[#4a90e2]" /> less than usual
      </p>
      {data?.baseline_kind === 'cold_start' ? (
        <p className="mt-1 text-warn">baseline warming up</p>
      ) : null}
    </div>
  )
}
