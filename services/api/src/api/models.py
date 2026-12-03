"""Wire shapes for the public API (docs/05-api-contract.md)."""

from dataclasses import dataclass, field
from datetime import datetime

# The contract fixes this order: `states` entries are arrays, not objects.
FIELDS: tuple[str, ...] = (
    "icao24",
    "callsign",
    "lon",
    "lat",
    "alt_m",
    "vel_ms",
    "track_deg",
    "vrate_ms",
    "on_ground",
    "category",
    "squawk",
    "pos_age_s",
)


@dataclass(frozen=True, slots=True)
class StateRow:
    """One aircraft at one snapshot, already normalised to SI units."""

    icao24: str
    callsign: str | None
    lon: float
    lat: float
    alt_m: float | None
    vel_ms: float | None
    track_deg: float | None
    vrate_ms: float | None
    on_ground: bool | None
    category: int | None
    squawk: str | None
    pos_age_s: int | None

    def as_list(self) -> list[object]:
        """Positional form, in `FIELDS` order."""
        return [
            self.icao24,
            self.callsign,
            self.lon,
            self.lat,
            self.alt_m,
            self.vel_ms,
            self.track_deg,
            self.vrate_ms,
            self.on_ground,
            self.category,
            self.squawk,
            self.pos_age_s,
        ]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """All state vectors sharing one `snapshot_time`."""

    snapshot_time: datetime
    states: tuple[StateRow, ...]


@dataclass(frozen=True, slots=True)
class Stats:
    """`GET /stats` numbers, computed in one query."""

    aircraft_now: int
    snapshot_time: datetime | None
    collectors_online: int
    rows_today: int
    dq_status: str | None


@dataclass(frozen=True, slots=True)
class DestinationCandidate:
    """One route-lookup destination and its historical share for the callsign."""

    icao: str
    p: float


@dataclass(frozen=True, slots=True)
class AircraftDestination:
    """The latest `ml.dest_predictions` row for the aircraft's active flight."""

    predicted_at: datetime
    method: str
    candidates: tuple[DestinationCandidate, ...]


@dataclass(frozen=True, slots=True)
class AircraftEta:
    """The latest `ml.eta_predictions` row for the aircraft's active flight."""

    airport_icao: str
    p10: datetime
    p50: datetime
    p90: datetime
    model_version: str


@dataclass(frozen=True, slots=True)
class AirportInfo:
    """Airport identity from `ref.airports` joined with `ref.countries` for UI tooltips."""

    icao: str
    name: str
    iata: str | None = None
    country: str | None = None


@dataclass(frozen=True, slots=True)
class AircraftDetail:
    """`GET /aircraft/{icao24}`. The enrichment fields stay NULL until `ref` and `core` fill."""

    snapshot_time: datetime
    state: StateRow
    registration: str | None
    typecode: str | None
    operator: str | None
    airline: str | None
    flight_id: str | None
    flight_first_seen: datetime | None
    dep_icao: str | None
    dep_source: str | None
    destination: AircraftDestination | None = None
    eta: AircraftEta | None = None
    airports: dict[str, AirportInfo] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AnomalyCell:
    """One flagged H3 cell in `ml.anomalies`."""

    h3: str
    observed: float
    expected: float
    z: float
    direction: str
    persistent: bool


@dataclass(frozen=True, slots=True)
class AnomalyBucket:
    """The flagged cells of one 15-minute bucket."""

    bucket: datetime
    baseline_kind: str
    cells: tuple[AnomalyCell, ...]


@dataclass(frozen=True, slots=True)
class ArrivalFlight:
    """One row of `GET /arrivals`."""

    icao24: str
    callsign: str | None
    dep_icao: str | None
    eta_p50: datetime
    eta_p10: datetime | None
    eta_p90: datetime | None
    distance_km: float
    phase: str


@dataclass(frozen=True, slots=True)
class Arrivals:
    airport_icao: str
    generated_at: datetime
    flights: tuple[ArrivalFlight, ...]
    airports: dict[str, AirportInfo] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TrackPoint:
    """One deduplicated position in `GET /aircraft/{icao24}/track`."""

    unix_s: int
    lon: float
    lat: float
    alt_m: float | None

    def as_list(self) -> list[object]:
        return [self.unix_s, self.lon, self.lat, self.alt_m]


@dataclass(frozen=True, slots=True)
class EventRow:
    """One row of `core.events`; shared by `GET /events` and the SSE `event` frame."""

    event_id: int
    ts: datetime
    kind: str
    severity: str
    title: str
    icao24: str | None
    airport_icao: str | None
    lon: float | None
    lat: float | None


@dataclass(frozen=True, slots=True)
class BriefingRow:
    """Latest passing briefing from `llm.briefings` (`GET /briefing/latest`)."""

    generated_at: datetime
    window_end: datetime
    model: str
    content_md: str
