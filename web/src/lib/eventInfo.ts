export interface EventExplanation {
  title: string
  meaning: string
  trigger: string
}

const SQUAWK_TRIGGER =
  'Airborne aircraft inside Europe transmitting this transponder code in at least 3 consecutive snapshots (gaps ≤ 30 min).'

/**
 * Plain-English explanations and exact backend trigger rules for every `core.events.kind`
 * (docs/04-pipelines.md, services/stream/src/stream/rules.py, orchestrator/anomalies.py).
 */
const EVENT_EXPLANATIONS: Record<string, EventExplanation> = {
  go_around: {
    title: 'Go-around (missed approach)',
    meaning:
      'The aircraft aborted its landing approach and climbed away for another attempt or a diversion.',
    trigger:
      'Descending (≤ −2 m/s) below 1,000 m AGL within 15 km of a target airport (VIE/BTS/BUD), then climbing (> +2 m/s) within 3 snapshots with no touchdown in between.',
  },
  squawk_7500: {
    title: 'Squawk 7500 — Unlawful interference',
    meaning: 'Unlawful interference (hijacking) emergency transponder code.',
    trigger: SQUAWK_TRIGGER,
  },
  squawk_7600: {
    title: 'Squawk 7600 — Radio failure',
    meaning: 'Radio communication failure — aircraft lost two-way voice contact with ATC.',
    trigger: SQUAWK_TRIGGER,
  },
  squawk_7700: {
    title: 'Squawk 7700 — General emergency',
    meaning: 'General emergency — urgent safety, medical, or technical situation declared by crew.',
    trigger: SQUAWK_TRIGGER,
  },
  anomaly_start: {
    title: 'Traffic anomaly started',
    meaning:
      'An airspace cluster has unusually high or low traffic compared to normal for this hour of the week. Low anomalies can also reflect ADS-B receiver coverage drops.',
    trigger:
      'Robust z-score |z| ≥ 3.5 against the hour-of-week median/MAD baseline persisting across 2 consecutive 15-minute buckets.',
  },
  anomaly_end: {
    title: 'Traffic anomaly ended',
    meaning: 'Traffic density in a previously flagged airspace cluster returned to normal levels.',
    trigger: 'Flagged H3 cluster dropped below the |z| ≥ 3.5 persistence threshold.',
  },
  holding: {
    title: 'Holding pattern',
    meaning: 'Aircraft is flying repeated loops while waiting for landing clearance or weather.',
    trigger: 'Sustained racetrack / circular track reversal in terminal airspace.',
  },
  collector_gap: {
    title: 'Collector gap',
    meaning:
      'Live ADS-B ingestion paused or fell behind, so traffic counts and events during this gap may be incomplete.',
    trigger: 'No successful OpenSky snapshot received from a collector within the expected window.',
  },
  dq_fail: {
    title: 'Data quality check failed',
    meaning: 'An automated pipeline freshness, completeness, or schema check reported a failure.',
    trigger: 'Scheduled dq_checks job recorded a failed check in ops.dq_results.',
  },
}

export function eventExplanation(kind: string): EventExplanation | null {
  return EVENT_EXPLANATIONS[kind] ?? null
}

export type EventFilterId = 'all' | 'go_around' | 'squawk' | 'anomaly' | 'ops'

export function matchesEventFilter(kind: string, filter: EventFilterId): boolean {
  if (filter === 'all') return true
  if (filter === 'go_around') return kind === 'go_around' || kind === 'holding'
  if (filter === 'squawk') return kind.startsWith('squawk_')
  if (filter === 'anomaly') return kind === 'anomaly_start' || kind === 'anomaly_end'
  return kind === 'collector_gap' || kind === 'dq_fail'
}
