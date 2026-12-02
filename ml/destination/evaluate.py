"""Pure destination accuracy evaluation.

The production extractor (`evaluation.sql`) feeds these functions. Keeping the comparison pure
means the same code can be tested and rerun on a fixture without a database.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from math import cos, radians, sin

from scipy.spatial import cKDTree

from ml.eta.features import angle_difference_deg, bearing_deg, distance_km

TRACK_TOLERANCE_DEG = 30.0
BASELINE_TYPES = frozenset({"large_airport", "medium_airport"})


@dataclass(frozen=True)
class Airport:
    icao: str
    lat: float
    lon: float
    type: str


@dataclass(frozen=True)
class TrackPoint:
    at: datetime
    lat: float
    lon: float
    track_deg: float | None


@dataclass(frozen=True)
class DestinationCase:
    flight_id: str
    arr_icao: str
    first_seen: datetime
    last_seen: datetime
    points: tuple[TrackPoint, ...]
    # progress fraction -> ordered top-3 candidates at that point
    predictions: Mapping[float, Sequence[str]]


@dataclass(frozen=True)
class Accuracy:
    fraction: float
    n: int
    top1: int
    top3: int
    baseline: int

    @property
    def top1_rate(self) -> float:
        return self.top1 / self.n if self.n else 0.0

    @property
    def top3_rate(self) -> float:
        return self.top3 / self.n if self.n else 0.0

    @property
    def baseline_rate(self) -> float:
        return self.baseline / self.n if self.n else 0.0


def progress_point(case: DestinationCase, fraction: float) -> TrackPoint | None:
    """The first track point at or after the requested fraction of the flight duration."""
    if not case.points:
        return None
    target = case.first_seen + (case.last_seen - case.first_seen) * fraction
    for point in sorted(case.points, key=lambda item: item.at):
        if point.at >= target:
            return point
    return sorted(case.points, key=lambda item: item.at)[-1]


def nearest_airport(point: TrackPoint, airports: Sequence[Airport]) -> Airport | None:
    """The nearest large/medium airport within +/-30 degrees of the current track."""
    return AirportIndex(airports).nearest(point)


class AirportIndex:
    """KD-tree of eligible airports on the unit sphere.

    A full evaluation has hundreds of thousands of track points; scanning every airport for each
    point is quadratic. The tree keeps the 128 nearest airports as candidates, then applies the
    exact track-corridor test to those.
    """

    def __init__(self, airports: Sequence[Airport], k: int = 128) -> None:
        self.airports = [airport for airport in airports if airport.type in BASELINE_TYPES]
        self.k = min(k, max(1, len(self.airports)))
        self._tree = (
            cKDTree([_unit_vector(airport.lat, airport.lon) for airport in self.airports])
            if self.airports
            else None
        )

    def nearest(self, point: TrackPoint) -> Airport | None:
        if point.track_deg is None or self._tree is None:
            return None
        _, indexes = self._tree.query(_unit_vector(point.lat, point.lon), k=self.k)
        candidates = [indexes] if self.k == 1 else indexes
        best: tuple[float, Airport] | None = None
        for index in candidates:
            airport = self.airports[int(index)]
            bearing = bearing_deg(point.lat, point.lon, airport.lat, airport.lon)
            if abs(angle_difference_deg(point.track_deg, bearing)) > TRACK_TOLERANCE_DEG:
                continue
            distance = distance_km(point.lat, point.lon, airport.lat, airport.lon)
            if best is None or distance < best[0]:
                best = (distance, airport)
        return None if best is None else best[1]


def _unit_vector(lat: float, lon: float) -> tuple[float, float, float]:
    lat_rad = radians(lat)
    lon_rad = radians(lon)
    return (cos(lat_rad) * cos(lon_rad), cos(lat_rad) * sin(lon_rad), sin(lat_rad))


def accuracy(
    cases: Sequence[DestinationCase],
    airports: Sequence[Airport],
    fractions: Sequence[float] = (0.1, 0.5, 0.9),
) -> list[Accuracy]:
    """Top-1/top-3 route accuracy and the nearest-airport baseline by progress fraction."""
    results: list[Accuracy] = []
    airport_index = AirportIndex(airports)
    for fraction in fractions:
        n = top1 = top3 = baseline = 0
        for case in cases:
            point = progress_point(case, fraction)
            if point is None:
                continue
            predicted = list(case.predictions.get(fraction, ()))
            if not predicted:
                continue
            n += 1
            if predicted[0] == case.arr_icao:
                top1 += 1
                top3 += 1
            elif case.arr_icao in predicted[:3]:
                top3 += 1
            candidate = airport_index.nearest(point)
            if candidate is not None and candidate.icao == case.arr_icao:
                baseline += 1
        results.append(Accuracy(fraction, n, top1, top3, baseline))
    return results
