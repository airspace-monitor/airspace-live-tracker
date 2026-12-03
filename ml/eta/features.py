"""ETA features from docs/06-ml.md#2--arrival-time-eta.

The functions are pure so the training extractor and the future stream-worker feature builder can
use exactly the same distance, bearing, candidate and baseline rules.
"""

from collections.abc import Sequence
from math import asin, atan2, cos, degrees, radians, sin, sqrt

EARTH_RADIUS_KM = 6371.0088
CANDIDATE_RADIUS_KM = 400.0
SERVING_RADIUS_KM = 150.0
CANDIDATE_TRACK_TOLERANCE_DEG = 30.0
CANDIDATE_ALTITUDE_M = 7000.0
CANDIDATE_VERTICAL_RATE_MS = -2.0
ALTITUDE_FLOOR_START_KM = 50.0
ALTITUDE_FLOOR_M_PER_KM = 25.0


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1 = radians(lat1)
    p2 = radians(lat2)
    dlat = p2 - p1
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(p1) * cos(p2) * sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(min(1.0, sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial true bearing from point 1 to point 2, clockwise from north."""
    p1 = radians(lat1)
    p2 = radians(lat2)
    dlon = radians(lon2 - lon1)
    y = sin(dlon) * cos(p2)
    x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dlon)
    return (degrees(atan2(y, x)) + 360) % 360


def angle_difference_deg(a: float, b: float) -> float:
    """Signed smallest difference `a − b`, in (−180, 180]."""
    return (a - b + 540) % 360 - 180


def distance_band(distance: float) -> str:
    """The three reporting bands in docs/06: 0–50, 50–150 and 150–400 km."""
    if distance < 50:
        return "0-50"
    if distance < 150:
        return "50-150"
    return "150-400"


def b1_band(distance: float) -> int:
    """The 25 km B1 lookup bucket; the coarse band is reporting only."""
    return max(0, int(distance // 25))


def is_inbound_candidate(
    *,
    on_ground: bool,
    distance: float,
    track_deg: float | None,
    bearing: float,
    recent_vertical_rates: Sequence[float | None],
    baro_altitude_m: float | None,
    max_distance_km: float = CANDIDATE_RADIUS_KM,
) -> bool:
    """The shared inbound-candidate rule from docs/04-pipelines.md#shared-definitions."""
    if on_ground or track_deg is None:
        return False
    if distance > max_distance_km:
        return False
    if abs(angle_difference_deg(track_deg, bearing)) > CANDIDATE_TRACK_TOLERANCE_DEG:
        return False
    if distance > ALTITUDE_FLOOR_START_KM and (
        baro_altitude_m is None or baro_altitude_m < distance * ALTITUDE_FLOOR_M_PER_KM
    ):
        return False
    descending = any(
        rate is not None and rate <= CANDIDATE_VERTICAL_RATE_MS for rate in recent_vertical_rates
    )
    low = baro_altitude_m is not None and baro_altitude_m <= CANDIDATE_ALTITUDE_M
    return descending or low


def height_above_airport_m(
    *,
    baro_altitude_m: float | None,
    geo_altitude_m: float | None,
    airport_elevation_m: float | None,
    qnh_hpa: float | None = None,
) -> float | None:
    """Height above the airport, using the QNH correction when both baro and QNH exist."""
    if airport_elevation_m is None:
        return None
    if baro_altitude_m is not None:
        corrected = (
            baro_altitude_m + 8.3 * (qnh_hpa - 1013.25) if qnh_hpa is not None else baro_altitude_m
        )
        return corrected - airport_elevation_m
    if geo_altitude_m is not None:
        return geo_altitude_m - airport_elevation_m
    return None


def wind_component_ms(
    *, wind_dir_deg: float | None, wind_speed_ms: float | None, runway_heading_deg: float
) -> float | None:
    """Headwind component along a runway; positive is a headwind."""
    if wind_dir_deg is None or wind_speed_ms is None:
        return None
    return wind_speed_ms * cos(radians(wind_dir_deg - runway_heading_deg))


def b0_seconds(distance: float, ground_speed_ms: float | None) -> float | None:
    """B0: distance / ground speed. No speed means no prediction."""
    if ground_speed_ms is None or ground_speed_ms <= 0:
        return None
    return distance * 1000.0 / ground_speed_ms
