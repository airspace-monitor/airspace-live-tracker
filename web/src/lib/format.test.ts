import { describe, expect, it } from 'vitest'
import {
  formatAge,
  formatAltitude,
  formatCount,
  formatDisplayDateTime,
  formatDisplayTime,
  formatEtaCountdown,
  formatEventKind,
  formatShortDisplayTime,
  formatSpeed,
  formatVerticalRate,
  snapshotAgeSeconds,
} from './format'

describe('formatCount', () => {
  it('groups thousands', () => {
    expect(formatCount(10943)).toBe('10,943')
  })
})

describe('snapshotAgeSeconds', () => {
  const now = Date.parse('2026-11-22T16:08:00Z')

  it('rounds to whole seconds', () => {
    expect(snapshotAgeSeconds('2026-11-22T16:07:25Z', now)).toBe(35)
  })

  it('handles missing and invalid timestamps', () => {
    expect(snapshotAgeSeconds(null, now)).toBeNull()
    expect(snapshotAgeSeconds('not-a-date', now)).toBeNull()
  })

  it('never returns a negative age', () => {
    expect(snapshotAgeSeconds('2026-11-22T16:09:00Z', now)).toBe(0)
  })
})

describe('formatAge', () => {
  it('uses seconds, minutes and hours', () => {
    expect(formatAge(34)).toBe('34 s ago')
    expect(formatAge(180)).toBe('3 min ago')
    expect(formatAge(7200)).toBe('2 h ago')
  })

  it('handles no data', () => {
    expect(formatAge(null)).toBe('no data')
  })
})

describe('formatDisplayTime', () => {
  it('uses the official winter zone name', () => {
    expect(formatDisplayTime('2026-11-18T16:58:30Z')).toBe('17:58:30 CET')
  })

  it('uses the summer zone name through the IANA zone', () => {
    expect(formatDisplayTime('2026-07-18T16:58:30Z')).toBe('18:58:30 CEST')
  })

  it('returns invalid input unchanged', () => {
    expect(formatDisplayTime('nope')).toBe('nope')
  })

  it('formats compact time and date+time in Vienna zone', () => {
    expect(formatShortDisplayTime('2026-11-18T16:58:30Z')).toBe('17:58 CET')
    expect(formatDisplayDateTime('2026-11-18T16:58:30Z')).toBe('18 Nov, 17:58 CET')
  })
})

describe('formatEventKind', () => {
  it('humanises snake_case kinds', () => {
    expect(formatEventKind('collector_gap')).toBe('collector gap')
  })
})

describe('formatEtaCountdown', () => {
  const now = Date.parse('2026-12-03T13:00:00Z')

  it('formats minutes, hours and <1m', () => {
    expect(formatEtaCountdown('2026-12-03T13:00:30Z', now)).toBe('<1m')
    expect(formatEtaCountdown('2026-12-03T13:14:00Z', now)).toBe('in 14m')
    expect(formatEtaCountdown('2026-12-03T14:05:00Z', now)).toBe('in 1h 05m')
  })

  it('returns null for past or invalid times', () => {
    expect(formatEtaCountdown('2026-12-03T12:55:00Z', now)).toBeNull()
    expect(formatEtaCountdown('bad', now)).toBeNull()
  })
})

describe('aircraft units', () => {
  it('formats SI telemetry in metric m, km/h and m/s', () => {
    expect(formatAltitude(10000)).toBe('10,000 m')
    expect(formatSpeed(200)).toBe('720 km/h')
    expect(formatVerticalRate(5)).toBe('+5.0 m/s')
    expect(formatVerticalRate(-5)).toBe('-5.0 m/s')
    expect(formatVerticalRate(0)).toBe('0.0 m/s')
    expect(formatVerticalRate(-0.04)).toBe('0.0 m/s')
  })

  it('shows an em dash for missing values', () => {
    expect(formatAltitude(null)).toBe('—')
    expect(formatSpeed(null)).toBe('—')
    expect(formatVerticalRate(null)).toBe('—')
  })
})
