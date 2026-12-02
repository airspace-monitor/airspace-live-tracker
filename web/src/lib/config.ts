/** One collector polls the world (D4); expected count drives the "1/1 collectors" label. */
export const EXPECTED_COLLECTORS = 1

/** A snapshot older than this is shown as stale instead of live (docs/05-api-contract.md). */
export const STALE_AFTER_SECONDS = 300

export const STATS_REFETCH_MS = 30_000
export const EVENTS_LIMIT = 20
/** The collector's nominal OpenSky polling cadence (docs/02-data-sources.md). */
export const SNAPSHOT_INTERVAL_SECONDS = 90
