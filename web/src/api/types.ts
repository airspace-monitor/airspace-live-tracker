/** Shapes from docs/05-api-contract.md. Units are SI; timestamps are ISO-8601 UTC. */

export interface Stats {
  aircraft_now: number
  snapshot_time: string | null
  collectors_online: number
  rows_today: number
  dq_status: string | null
}

export type SnapshotValue = string | number | boolean | null

/** One live snapshot; `states` is column-oriented via `fields` (docs/05-api-contract.md). */
export interface Snapshot {
  snapshot_time: string
  next_expected_at: string
  fields: string[]
  states: SnapshotValue[][]
}

export type EventSeverity = 'info' | 'warn' | 'alert'

export interface EventRow {
  event_id: number
  ts: string
  kind: string
  severity: EventSeverity
  title: string
  icao24: string | null
  airport_icao: string | null
  lon: number | null
  lat: number | null
}

export interface EventsPage {
  events: EventRow[]
  next_cursor: { before_ts: string; before_id: number } | null
}

/** `[unix_s, lon, lat, alt_m]` from `GET /aircraft/{icao24}/track`. */
export type TrackPoint = [number, number, number, number | null]

export interface AircraftTrack {
  icao24: string
  points: TrackPoint[]
}

export interface AircraftState {
  time: string
  lon: number
  lat: number
  alt_m: number | null
  vel_ms: number | null
  track_deg: number | null
  vrate_ms: number | null
  pos_age_s: number | null
}

export interface AircraftFlight {
  flight_id: string
  first_seen: string | null
  dep_icao: string | null
  dep_source: string | null
}

export interface DestinationCandidate {
  icao: string
  p: number
}

export interface AircraftDestination {
  predicted_at: string
  method: string
  candidates: DestinationCandidate[]
}

export interface AircraftEta {
  airport_icao: string
  p10: string
  p50: string
  p90: string
  model_version: string
}

export type ArrivalPhase = 'landed' | 'approach' | 'descent' | 'cruise'

export interface ArrivalFlight {
  icao24: string
  callsign: string | null
  dep_icao: string | null
  eta_p50: string
  eta_p10: string | null
  eta_p90: string | null
  distance_km: number
  phase: ArrivalPhase
}

export interface AirportInfo {
  name: string
  iata: string | null
  country: string | null
}

export interface Arrivals {
  airport_icao: string
  generated_at: string
  flights: ArrivalFlight[]
  airports?: Record<string, AirportInfo>
}

export type AnomalyDirection = 'high' | 'low'

export interface AnomalyCell {
  h3: string
  observed: number
  expected: number
  z: number
  direction: AnomalyDirection
  persistent: boolean
}

export interface AnomalyBucket {
  bucket: string
  baseline_kind: 'hour_of_week' | 'cold_start'
  cells: AnomalyCell[]
}

/** `GET /aircraft/{icao24}` (docs/05-api-contract.md). destination/eta are null until M4. */
export interface AircraftDetail {
  icao24: string
  callsign: string | null
  registration: string | null
  typecode: string | null
  operator: string | null
  airline: string | null
  last_state: AircraftState
  flight: AircraftFlight | null
  destination: AircraftDestination | null
  eta: AircraftEta | null
  airports?: Record<string, AirportInfo>
}

/** `GET /briefing/latest` (docs/05-api-contract.md). */
export interface Briefing {
  generated_at: string
  window_end: string
  model: string
  content_md: string
  next_at: string
}

/** `POST /chat` (docs/05-api-contract.md). */
export interface ChatResponse {
  answer_md: string
  sql: string | null
  columns: string[]
  rows: (string | number | boolean | null)[][]
  latency_ms: number
}
