import type { AirportInfo } from '../api/types'
import { formatAirportSubtitle, resolveAirport } from '../lib/airports'
import { HoverTip } from './HoverTip'

interface AirportCodeProps {
  icao: string
  airports?: Record<string, AirportInfo>
  showIndicator?: boolean
  className?: string
}

/** Renders an ICAO airport code with its full name, IATA code, and country on hover/focus. */
export function AirportCode({
  icao,
  airports,
  showIndicator = false,
  className = '',
}: AirportCodeProps) {
  const code = icao.toUpperCase()
  const info = resolveAirport(code, airports)
  if (!info) {
    return <span className={`font-mono ${className}`}>{code}</span>
  }
  const subtitle = formatAirportSubtitle(info)
  return (
    <HoverTip
      title={info.iata ? `${code} · ${info.iata}` : code}
      body={info.name}
      detail={subtitle || undefined}
      detailLabel="Info"
      showIndicator={showIndicator}
      width={248}
      className={`font-mono ${className}`}
    >
      {code}
    </HoverTip>
  )
}
