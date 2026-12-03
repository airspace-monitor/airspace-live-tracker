import type { AirportInfo } from '../api/types'

/** Built-in metadata for our three target airports, used as fallback when API metadata is absent. */
export const TARGET_AIRPORTS: Record<string, AirportInfo> = {
  LOWW: { name: 'Vienna International Airport', iata: 'VIE', country: 'Austria' },
  LZIB: { name: 'M. R. Štefánik Airport (Bratislava)', iata: 'BTS', country: 'Slovakia' },
  LHBP: { name: 'Budapest Liszt Ferenc International Airport', iata: 'BUD', country: 'Hungary' },
}

export function resolveAirport(
  icao: string | null | undefined,
  airports?: Record<string, AirportInfo>,
): AirportInfo | null {
  if (!icao) return null
  const key = icao.toUpperCase()
  return airports?.[key] ?? TARGET_AIRPORTS[key] ?? null
}

export function formatAirportSubtitle(info: AirportInfo): string {
  return [info.iata ? `IATA ${info.iata}` : null, info.country].filter(Boolean).join(' · ')
}
