import { DISPLAY_TIME_ZONE } from './config'

const countFormat = new Intl.NumberFormat('en-GB')
const viennaTimeFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: DISPLAY_TIME_ZONE,
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})
const viennaShortTimeFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: DISPLAY_TIME_ZONE,
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})
const viennaDateFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: DISPLAY_TIME_ZONE,
  day: '2-digit',
  month: 'short',
})
const viennaZoneFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: DISPLAY_TIME_ZONE,
  timeZoneName: 'short',
})

export function formatCount(value: number): string {
  return countFormat.format(value)
}

/** Whole seconds between a snapshot timestamp and `nowMs`; null when there is no valid time. */
export function snapshotAgeSeconds(snapshotTime: string | null, nowMs: number): number | null {
  if (snapshotTime === null) return null
  const parsed = Date.parse(snapshotTime)
  if (Number.isNaN(parsed)) return null
  return Math.max(0, Math.round((nowMs - parsed) / 1000))
}

export function formatAge(seconds: number | null): string {
  if (seconds === null) return 'no data'
  if (seconds < 120) return `${seconds} s ago`
  const minutes = Math.round(seconds / 60)
  if (minutes < 120) return `${minutes} min ago`
  return `${Math.round(minutes / 60)} h ago`
}

/** "18:58:30 CEST"; storage remains UTC, but people read Vienna wall-clock time. */
export function formatDisplayTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const zone =
    viennaZoneFormat
      .formatToParts(date)
      .find((part) => part.type === 'timeZoneName')?.value ?? 'CET'
  return `${viennaTimeFormat.format(date)} ${zone}`
}

/** "15:38 CET"; compact Vienna wall-clock time without seconds (for ETA estimates). */
export function formatShortDisplayTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const zone =
    viennaZoneFormat
      .formatToParts(date)
      .find((part) => part.type === 'timeZoneName')?.value ?? 'CET'
  return `${viennaShortTimeFormat.format(date)} ${zone}`
}

/** "03 Dec, 15:38 CET"; Vienna date and time for feeds and timestamps that span days. */
export function formatDisplayDateTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const zone =
    viennaZoneFormat
      .formatToParts(date)
      .find((part) => part.type === 'timeZoneName')?.value ?? 'CET'
  return `${viennaDateFormat.format(date)}, ${viennaShortTimeFormat.format(date)} ${zone}`
}

/** Compact p10–p90 arrival range in Vienna time, e.g. "14:19–14:25". */
export function formatTimeRange(startIso: string, endIso: string): string {
  const start = new Date(startIso)
  const end = new Date(endIso)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return `${startIso}–${endIso}`
  }
  return `${viennaShortTimeFormat.format(start)}–${viennaShortTimeFormat.format(end)}`
}

/** Relative countdown until an ETA timestamp, e.g. "in 14m" or "in 1h 05m"; null if past. */
export function formatEtaCountdown(iso: string, nowMs: number): string | null {
  const target = Date.parse(iso)
  if (Number.isNaN(target)) return null
  const diffS = Math.round((target - nowMs) / 1000)
  if (diffS < 0) return null
  if (diffS < 60) return '<1m'
  const minutes = Math.round(diffS / 60)
  if (minutes < 60) return `in ${minutes}m`
  const hours = Math.floor(minutes / 60)
  const rem = minutes % 60
  return `in ${hours}h ${String(rem).padStart(2, '0')}m`
}

export function formatEventKind(kind: string): string {
  return kind.replaceAll('_', ' ')
}

const KMH_PER_MS = 3.6

export function formatAltitude(altM: number | null): string {
  return altM === null ? '—' : `${countFormat.format(Math.round(altM))} m`
}

export function formatSpeed(velMs: number | null): string {
  return velMs === null ? '—' : `${countFormat.format(Math.round(velMs * KMH_PER_MS))} km/h`
}

export function formatVerticalRate(vrateMs: number | null): string {
  if (vrateMs === null) return '—'
  const rounded = Math.round(vrateMs * 10) / 10
  const normalized = Object.is(rounded, -0) ? 0 : rounded
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(1)} m/s`
}
