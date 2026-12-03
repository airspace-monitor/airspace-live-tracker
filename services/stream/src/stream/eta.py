"""ETA feature extraction for the stream-worker.

The SQL in `stream.store` returns raw observations and airport/METAR columns. This module turns
them into the exact `EtaInput` used by training, using the shared `ml.eta.features` rules.
"""

from datetime import datetime

from ml.eta.features import (
    SERVING_RADIUS_KM,
    angle_difference_deg,
    bearing_deg,
    distance_band,
    distance_km,
    height_above_airport_m,
    is_inbound_candidate,
)
from ml.eta.predictor import EtaInput


def candidate(
    *,
    at: datetime,
    flight_id: str,
    icao24: str,
    airport_icao: str,
    state_lat: float,
    state_lon: float,
    airport_lat: float,
    airport_lon: float,
    airport_elevation_m: float | None,
    baro_altitude_m: float | None,
    geo_altitude_m: float | None,
    velocity_ms: float | None,
    true_track_deg: float | None,
    vertical_rate_ms: float | None,
    on_ground: bool | None,
    qnh_hpa: float | None,
    wind_dir_deg: float | None,
    wind_speed_ms: float | None,
    visibility_m: float | None,
    ceiling_m: float | None,
    flight_category: str | None,
    typecode: str | None,
) -> EtaInput | None:
    """One candidate, or None when the snapshot is not an inbound approach to this airport."""
    if true_track_deg is None or on_ground is True:
        return None
    distance = distance_km(state_lat, state_lon, airport_lat, airport_lon)
    bearing = bearing_deg(state_lat, state_lon, airport_lat, airport_lon)
    track_diff = angle_difference_deg(true_track_deg, bearing)
    if not is_inbound_candidate(
        on_ground=on_ground is True,
        distance=distance,
        track_deg=true_track_deg,
        bearing=bearing,
        recent_vertical_rates=() if vertical_rate_ms is None else (vertical_rate_ms,),
        baro_altitude_m=baro_altitude_m,
        max_distance_km=SERVING_RADIUS_KM,
    ):
        return None
    height = height_above_airport_m(
        baro_altitude_m=baro_altitude_m,
        geo_altitude_m=geo_altitude_m,
        airport_elevation_m=airport_elevation_m,
        qnh_hpa=qnh_hpa,
    )
    return EtaInput(
        flight_id=flight_id,
        icao24=icao24,
        airport_icao=airport_icao,
        snapshot_time=at,
        distance_km=distance,
        ground_speed_ms=velocity_ms,
        baro_altitude_m=baro_altitude_m,
        height_above_airport_m=height,
        vertical_rate_ms=vertical_rate_ms,
        track_diff_deg=track_diff,
        hour_of_day=at.hour,
        day_of_week=at.isoweekday(),
        wind_dir_deg=wind_dir_deg,
        wind_speed_ms=wind_speed_ms,
        visibility_m=visibility_m,
        ceiling_m=ceiling_m,
        flight_category=flight_category,
        typecode=typecode,
        distance_band=distance_band(distance),
    )
