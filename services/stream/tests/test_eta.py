from datetime import UTC, datetime

from ml.eta.features import bearing_deg
from stream.eta import candidate

T0 = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
LOWW = (48.110298, 16.5697, 183.0)


def test_candidate_builds_the_training_features() -> None:
    lat, lon = 48.13, 16.60
    track = bearing_deg(lat, lon, LOWW[0], LOWW[1])
    row = candidate(
        at=T0,
        flight_id="f1",
        icao24="4ca123",
        airport_icao="LOWW",
        state_lat=lat,
        state_lon=lon,
        airport_lat=LOWW[0],
        airport_lon=LOWW[1],
        airport_elevation_m=LOWW[2],
        baro_altitude_m=700,
        geo_altitude_m=None,
        velocity_ms=80,
        true_track_deg=track,
        vertical_rate_ms=-3,
        on_ground=False,
        qnh_hpa=1013.25,
        wind_dir_deg=0,
        wind_speed_ms=5,
        visibility_m=10000,
        ceiling_m=1500,
        flight_category="VFR",
        typecode="A320",
    )

    assert row is not None
    assert row.airport_icao == "LOWW"
    assert row.distance_km < 5
    assert row.height_above_airport_m == 517
    assert row.distance_band == "0-50"


def test_candidate_rejects_an_aircraft_moving_away() -> None:
    lat, lon = 48.13, 16.60
    track = (bearing_deg(lat, lon, LOWW[0], LOWW[1]) + 180) % 360
    assert (
        candidate(
            at=T0,
            flight_id="f1",
            icao24="4ca123",
            airport_icao="LOWW",
            state_lat=lat,
            state_lon=lon,
            airport_lat=LOWW[0],
            airport_lon=LOWW[1],
            airport_elevation_m=LOWW[2],
            baro_altitude_m=700,
            geo_altitude_m=None,
            velocity_ms=80,
            true_track_deg=track,
            vertical_rate_ms=-3,
            on_ground=False,
            qnh_hpa=1013.25,
            wind_dir_deg=0,
            wind_speed_ms=5,
            visibility_m=10000,
            ceiling_m=1500,
            flight_category="VFR",
            typecode="A320",
        )
        is None
    )


def test_candidate_rejects_distant_or_low_remote_approaches() -> None:
    # Munich (~355 km west of LOWW) at 800 m pointing toward Vienna: rejected.
    munich = (48.3538, 11.7861)
    assert (
        candidate(
            at=T0,
            flight_id="f2",
            icao24="4ca124",
            airport_icao="LOWW",
            state_lat=munich[0],
            state_lon=munich[1],
            airport_lat=LOWW[0],
            airport_lon=LOWW[1],
            airport_elevation_m=LOWW[2],
            baro_altitude_m=800,
            geo_altitude_m=None,
            velocity_ms=80,
            true_track_deg=bearing_deg(munich[0], munich[1], LOWW[0], LOWW[1]),
            vertical_rate_ms=-3,
            on_ground=False,
            qnh_hpa=1013.25,
            wind_dir_deg=0,
            wind_speed_ms=5,
            visibility_m=10000,
            ceiling_m=1500,
            flight_category="VFR",
            typecode="A320",
        )
        is None
    )
    # 100 km west of LOWW at 800 m (below the 2,500 m floor): rejected.
    linz = (48.2332, 14.1875)
    assert (
        candidate(
            at=T0,
            flight_id="f3",
            icao24="4ca125",
            airport_icao="LOWW",
            state_lat=linz[0],
            state_lon=linz[1],
            airport_lat=LOWW[0],
            airport_lon=LOWW[1],
            airport_elevation_m=LOWW[2],
            baro_altitude_m=800,
            geo_altitude_m=None,
            velocity_ms=80,
            true_track_deg=bearing_deg(linz[0], linz[1], LOWW[0], LOWW[1]),
            vertical_rate_ms=-3,
            on_ground=False,
            qnh_hpa=1013.25,
            wind_dir_deg=0,
            wind_speed_ms=5,
            visibility_m=10000,
            ceiling_m=1500,
            flight_category="VFR",
            typecode="A320",
        )
        is None
    )
