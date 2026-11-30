# ruff: noqa: E501  (data tables and SQL templates read better unwrapped)
"""Writes db/seeds/fixture/fixture.sql: the synthetic fixture database (M1.17).

`uv run python db/seeds/fixture/generate.py` (seeded, so the output only changes with this file).
Everything is made up (D21): no OpenSky data is republished, and every load has the same rows,
which the LLM golden set (M5.5) relies on.

The data covers the 2 hours before the moment it is loaded, so the local live map shows it and
raw retention never drops it. Timestamps are offsets from `fixture.anchor` = load time - 2 h,
rounded down to the 90 s grid.

Contents: the three target airports and seven others; ten airlines; 162 aircraft on 80 snapshots
(90 s apart): 120 cruising over Europe, 30 arriving at LOWW, LZIB or LHBP (one with a go-around
at LOWW), 12 departing; one squawks 7700. Plus their batches, flights, events, METARs, carbon
readings and mode, data-quality results, job runs and route lookups, and the traffic aggregate
refreshed over the window.
"""

import math
import random
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import h3

OUT = Path(__file__).with_name("fixture.sql")
SNAPSHOTS = 80
STEP_S = 90
rng = random.Random(2026)

AIRPORTS = [  # icao, iata, name, type, lat, lon, elevation_m, country, target
    ("LOWW", "VIE", "Vienna International Airport", "large_airport", 48.1103, 16.5697, 183, "AT", True),
    ("LZIB", "BTS", "M. R. Štefánik Airport", "medium_airport", 48.1702, 17.2127, 133, "SK", True),
    ("LHBP", "BUD", "Budapest Liszt Ferenc International Airport", "large_airport", 47.4298, 19.2611, 151, "HU", True),
    ("EDDM", "MUC", "Munich Airport", "large_airport", 48.3538, 11.7861, 453, "DE", False),
    ("EDDF", "FRA", "Frankfurt am Main Airport", "large_airport", 50.0333, 8.5706, 111, "DE", False),
    ("LKPR", "PRG", "Václav Havel Airport Prague", "large_airport", 50.1008, 14.2600, 380, "CZ", False),
    ("EPWA", "WAW", "Warsaw Chopin Airport", "large_airport", 52.1657, 20.9671, 110, "PL", False),
    ("LIRF", "FCO", "Rome Fiumicino Airport", "large_airport", 41.8003, 12.2389, 4, "IT", False),
    ("LOWG", "GRZ", "Graz Airport", "medium_airport", 46.9911, 15.4396, 340, "AT", False),
    ("LOWI", "INN", "Innsbruck Airport", "medium_airport", 47.2602, 11.3439, 581, "AT", False),
]  # fmt: skip
AIRLINES = [
    ("AUA", "Austrian Airlines", "Austria"), ("WZZ", "Wizz Air", "Hungary"),
    ("RYR", "Ryanair", "Ireland"), ("DLH", "Lufthansa", "Germany"), ("LOT", "LOT Polish Airlines", "Poland"),
    ("EWG", "Eurowings", "Germany"), ("SWR", "Swiss International Air Lines", "Switzerland"),
    ("AFR", "Air France", "France"), ("BAW", "British Airways", "United Kingdom"), ("KLM", "KLM", "Netherlands"),
]  # fmt: skip
TYPES = [("A320", "Airbus", "A320-214"), ("A21N", "Airbus", "A321neo"), ("B738", "Boeing", "737-8AS"),
         ("E195", "Embraer", "ERJ-195LR"), ("DH8D", "De Havilland Canada", "Dash 8-400")]  # fmt: skip
TARGETS = {a[0]: a for a in AIRPORTS if a[8]}


@dataclass
class Point:
    k: int  # snapshot index
    lat: float
    lon: float
    alt_m: float | None
    vel: float
    track: float
    vrate: float
    ground: bool
    squawk: str = "1000"


@dataclass
class Aircraft:
    icao24: str
    callsign: str
    airline: str
    kind: str  # cruise | arrival | departure
    points: list[Point] = field(default_factory=list)
    airport: str | None = None
    landed_k: int | None = None
    go_around_k: int | None = None


def move(lat: float, lon: float, track_deg: float, metres: float) -> tuple[float, float]:
    t = math.radians(track_deg)
    dlat = metres * math.cos(t) / 111_320
    dlon = metres * math.sin(t) / (111_320 * math.cos(math.radians(lat)))
    return lat + dlat, lon + dlon


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    y = (lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return (math.degrees(math.atan2(y, lat2 - lat1)) + 360) % 360


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dy = (lat2 - lat1) * 111_320
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, dy)


def new_icao24(i: int) -> str:
    return f"fa{i:04x}"


def callsign(airline: str) -> str:
    return f"{airline}{rng.randint(10, 9899)}"


def cruise(i: int) -> Aircraft:
    airline = rng.choice(AIRLINES)[0]
    ac = Aircraft(new_icao24(i), callsign(airline), airline, "cruise")
    lat, lon = rng.uniform(40, 57), rng.uniform(-2, 30)
    track, alt, vel = (
        rng.uniform(0, 360),
        rng.choice([10360, 10970, 11580, 12190]),
        rng.uniform(210, 250),
    )
    first = rng.choice([0, 0, 0, rng.randint(0, 40)])
    last = rng.choice([SNAPSHOTS - 1, SNAPSHOTS - 1, rng.randint(first + 20, SNAPSHOTS - 1)])
    for k in range(first, last + 1):
        ac.points.append(Point(k, lat, lon, alt, vel, track, 0.0, False))
        lat, lon = move(lat, lon, track, vel * STEP_S)
        track = (track + rng.uniform(-1, 1)) % 360
    return ac


def arrival(i: int, airport: str, go_around: bool = False) -> Aircraft:
    airline = rng.choice(["AUA", "WZZ", "RYR", "DLH", "LOT", "EWG", "SWR"])
    ac = Aircraft(new_icao24(i), callsign(airline), airline, "arrival", airport=airport)
    _, _, _, _, alat, alon, elev, _, _ = TARGETS[airport]
    approach_bearing = rng.uniform(0, 360)
    lat, lon = move(alat, alon, approach_bearing, rng.uniform(120_000, 180_000))
    first = rng.randint(0, 30)
    alt, vel = rng.uniform(5500, 8500), 200.0
    k = first
    went_around = False
    while k < SNAPSHOTS:
        d = distance_m(lat, lon, alat, alon)
        track = bearing(lat, lon, alat, alon)
        if d < vel * STEP_S * 0.6:  # touchdown
            if go_around and not went_around:
                went_around = True
                ac.go_around_k = k
                ac.points.append(Point(k, lat, lon, elev + 250, 75, track, -3.5, False))
                k += 1
                lat, lon = move(lat, lon, track, 6000)
                ac.points.append(Point(k, lat, lon, elev + 600, 80, track, 8.0, False))
                k += 1
                lat, lon = move(alat, alon, (track + 180) % 360, 25_000)
                alt, vel = elev + 1200, 90
                continue
            ac.landed_k = k
            for g in range(5):
                if k + g >= SNAPSHOTS:
                    break
                glat, glon = move(alat, alon, track, 400 * g)
                ac.points.append(
                    Point(k + g, glat, glon, None, 12.0 if g else 60.0, track, 0.0, True)
                )
            break
        steps_left = max(d / (vel * STEP_S), 1)
        target_alt = elev + 50
        vrate = -(alt - target_alt) / steps_left / STEP_S
        ac.points.append(Point(k, lat, lon, alt, vel, track, vrate, False))
        lat, lon = move(lat, lon, track, vel * STEP_S)
        alt = max(alt + vrate * STEP_S, elev + 50)
        vel = max(70.0, vel - 6)
        k += 1
    return ac


def departure(i: int, airport: str) -> Aircraft:
    airline = rng.choice(["AUA", "WZZ", "RYR", "LOT", "EWG"])
    ac = Aircraft(new_icao24(i), callsign(airline), airline, "departure", airport=airport)
    _, _, _, _, alat, alon, elev, _, _ = TARGETS[airport]
    track = rng.uniform(0, 360)
    first = rng.randint(20, 60)
    for g in range(3):
        ac.points.append(Point(first + g, alat, alon, None, 8.0, track, 0.0, True))
    lat, lon, alt, vel = alat, alon, elev + 300.0, 80.0
    for k in range(first + 3, SNAPSHOTS):
        ac.points.append(Point(k, lat, lon, alt, vel, track, 12.0, False))
        lat, lon = move(lat, lon, track, vel * STEP_S)
        alt, vel = min(alt + 900, 11000), min(vel + 25, 240)
    return ac


def build() -> list[Aircraft]:
    fleet = [cruise(i) for i in range(120)]
    targets = list(TARGETS)
    for j in range(30):
        fleet.append(arrival(120 + j, targets[j % 3], go_around=(j == 0)))
    for j in range(12):
        fleet.append(departure(150 + j, targets[j % 3]))
    squawker = next(a for a in fleet if a.kind == "cruise" and len(a.points) == SNAPSHOTS)
    for p in squawker.points[30:42]:  # squawks 7700 for 12 snapshots
        p.squawk = "7700"
    return fleet


def q(v: object) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 6)) if isinstance(v, float) else str(v)
    return "'" + str(v).replace("'", "''") + "'"


def values(rows: list[tuple]) -> str:
    return ",\n".join("(" + ", ".join(q(v) for v in r) + ")" for r in rows)


def at(seconds: float) -> str:
    return f"(SELECT anchor FROM fixture) + interval '{int(seconds)} seconds'"


def write(fleet: list[Aircraft]) -> str:
    ids = random.Random(7)
    uid = lambda: str(uuid.UUID(int=ids.getrandbits(128), version=4))  # noqa: E731
    out = [
        "-- Generated by db/seeds/fixture/generate.py: do not edit. Synthetic data (D21).",
        "-- Load into an empty, migrated database as postgres: psql -v ON_ERROR_STOP=1 -f fixture.sql",
        "BEGIN;",
        "CREATE TEMP TABLE fixture ON COMMIT DROP AS SELECT to_timestamp(floor((extract(epoch FROM now()) - 7200) / 90) * 90) AS anchor;",
        "INSERT INTO ops.collectors (collector_id, owner, api_key_hash) VALUES ('fixture-01', 'fixture', 'no key: fixture data');",
    ]
    out.append(
        "INSERT INTO ref.airports (icao, iata, name, type, lat, lon, elevation_m, country, is_target, geom) VALUES"
    )
    out.append(
        ",\n".join(
            f"({q(a[0])}, {q(a[1])}, {q(a[2])}, {q(a[3])}, {a[4]}, {a[5]}, {a[6]}, {q(a[7])}, {q(a[8])},"
            f" ST_SetSRID(ST_MakePoint({a[5]}, {a[4]}), 4326)::geography)"
            for a in AIRPORTS
        )
        + ";"
    )
    out.append("INSERT INTO ref.airlines (icao, name, country) VALUES\n" + values(AIRLINES) + ";")
    aircraft_rows = []
    for ac in fleet:
        tc, man, model = rng.choice(TYPES)
        reg = "FX-" + "".join(rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(3))
        name = next(a[1] for a in AIRLINES if a[0] == ac.airline)
        aircraft_rows.append((ac.icao24, reg, tc, man, model, name, ac.airline))
    out.append(
        "INSERT INTO ref.aircraft (icao24, registration, typecode, manufacturer, model, operator, operator_icao) VALUES\n"
        + values(aircraft_rows)
        + ";"
    )

    # Batches: one per snapshot, plus the rows of each.
    batch_ids = [uid() for _ in range(SNAPSHOTS)]
    counts = [0] * SNAPSHOTS
    sv_rows = []
    for ac in fleet:
        for p in ac.points:
            counts[p.k] += 1
            cell = None if p.lat is None else h3.str_to_int(h3.latlng_to_cell(p.lat, p.lon, 4))
            sv_rows.append((p.k, ac.icao24, ac.callsign.ljust(8), p.lon, p.lat, p.alt_m,
                            None if p.alt_m is None else p.alt_m + 120, p.ground, p.vel, p.track,
                            p.vrate, p.squawk, cell))  # fmt: skip
    out.append(
        "INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time,"
        " received_at, http_status, credits_remaining, n_states, n_inserted)\nSELECT v.batch_id::uuid, 'fixture-01',"
        " 'states_global', f.anchor + v.k * interval '90 seconds' - interval '2 seconds', f.anchor + v.k * interval '90 seconds',"
        " f.anchor + v.k * interval '90 seconds' + interval '5 seconds', 200, 3000 - 4 * v.k, v.n, v.n\n"
        "FROM fixture f, (VALUES\n"
        + values([(b, k, counts[k]) for k, b in enumerate(batch_ids)])
        + "\n) AS v(batch_id, k, n);"
    )
    out.append(
        "INSERT INTO raw.state_vectors (snapshot_time, icao24, callsign, origin_country, time_position, last_contact,"
        " lon, lat, baro_altitude_m, geo_altitude_m, on_ground, velocity_ms, true_track_deg, vertical_rate_ms,"
        " squawk, spi, position_source, category, h3_r4, batch_id)\nSELECT t.ts, v.icao24, v.callsign, 'Fixture',"
        " t.ts - interval '1 second', t.ts - interval '1 second', v.lon, v.lat, v.alt, v.geo, v.ground, v.vel,"
        " v.track, v.vrate, v.squawk, false, 0, 0, v.h3, b.batch_id\nFROM fixture f, (VALUES\n"
        + values(sv_rows)
        + "\n) AS v(k, icao24, callsign, lon, lat, alt, geo, ground, vel, track, vrate, squawk, h3)\n"
        "CROSS JOIN LATERAL (SELECT f.anchor + v.k * interval '90 seconds' AS ts) t\n"
        "JOIN ops.ingest_batches b ON b.snapshot_time = t.ts AND b.collector_id = 'fixture-01';"
    )

    # Flights, as flights_sessionizer would store them.
    flight_rows, event_rows, routes = [], [], {}
    end_k = SNAPSHOTS - 1
    for ac in fleet:
        pts = ac.points
        airborne = [p for p in pts if not p.ground]
        if not airborne:
            continue
        first, last = airborne[0].k if ac.kind == "departure" else pts[0].k, pts[-1].k
        alts = [p.alt_m for p in airborne if p.alt_m is not None]
        active = last >= end_k - 13  # last seen within 20 min of the end
        status = "active" if active else ("completed" if pts[-1].ground else "lost")
        dep = ac.airport if ac.kind == "departure" else None
        arr = ac.airport if ac.kind == "arrival" and ac.landed_k is not None else None
        flight_rows.append((uid(), ac.icao24, ac.callsign, first * STEP_S, last * STEP_S, dep,
                            "observed" if dep else None, arr, "observed" if arr else None,
                            None if ac.landed_k is None else ac.landed_k * STEP_S - 1,
                            "on_ground" if arr else None, "uncorrected" if arr else None,
                            status, not active, max(alts) if alts else None, len(pts) - (3 if dep else 0)))  # fmt: skip
        if ac.kind == "arrival":
            routes[ac.callsign] = ac.airport
        if ac.go_around_k is not None:
            p = next(x for x in pts if x.k == ac.go_around_k + 1)
            event_rows.append((f"go_around:{ac.icao24}:{{ts}}", p.k * STEP_S, "go_around", "info", p.lon, p.lat,
                               ac.icao24, ac.callsign, ac.airport, f"Go-around at {ac.airport} ({ac.callsign})"))  # fmt: skip
        squawk = [p for p in pts if p.squawk == "7700"]
        if squawk:
            p = squawk[0]
            event_rows.append((f"squawk_7700:{ac.icao24}:{{ts}}", p.k * STEP_S, "squawk_7700", "alert", p.lon,
                               p.lat, ac.icao24, ac.callsign, None, f"Squawk 7700 emergency ({ac.callsign})"))  # fmt: skip
    out.append(
        "INSERT INTO core.flights (flight_id, icao24, callsign, first_seen, last_seen, dep_icao, dep_source, arr_icao,"
        " arr_source, arrived_at, arrival_method, height_method, status, finalized, max_alt_m, n_points)\n"
        "SELECT v.id::uuid, v.icao24, v.callsign, f.anchor + v.fs * interval '1 second', f.anchor + v.ls * interval '1 second',"
        " v.dep, v.dep_src, v.arr, v.arr_src, f.anchor + v.arrived * interval '1 second', v.method, v.height, v.status,"
        " v.finalized, v.max_alt, v.n\nFROM fixture f, (VALUES\n"
        + values(flight_rows)
        + "\n) AS v(id, icao24, callsign, fs, ls, dep, dep_src, arr, arr_src, arrived, method, height, status, finalized, max_alt, n);"
    )
    out.append(
        "INSERT INTO core.events (dedupe_key, ts, kind, severity, lon, lat, icao24, callsign, airport_icao, title)\n"
        "SELECT replace(v.key, '{ts}', to_char((f.anchor + v.off * interval '1 second') AT TIME ZONE 'UTC',"
        " 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')), f.anchor + v.off * interval '1 second', v.kind, v.severity, v.lon, v.lat,"
        " v.icao24, v.callsign, v.airport, v.title\nFROM fixture f, (VALUES\n"
        + values(event_rows)
        + "\n) AS v(key, off, kind, severity, lon, lat, icao24, callsign, airport, title);"
    )
    out.append(
        "UPDATE core.events e SET flight_id = fl.flight_id FROM core.flights fl"
        " WHERE e.icao24 = fl.icao24 AND e.ts BETWEEN fl.first_seen AND fl.last_seen;"
    )

    # Weather, carbon, data quality, job runs, routes.
    metar_rows = []
    for icao, *_rest in TARGETS.values():
        wind_dir, wind, temp = (
            rng.choice([90, 120, 290, 310]),
            rng.randint(4, 14),
            rng.randint(-2, 6),
        )
        for m in range(0, 121, 30):
            qnh = 1018 + rng.randint(-2, 2)
            ceiling = rng.choice([1200, 2500, 3500, None])
            cloud = f"BKN{ceiling // 100:03d}" if ceiling else "FEW040"
            t = f"M{-temp:02d}" if temp < 0 else f"{temp:02d}"
            raw = (
                f"METAR {icao} DDHHMMZ {wind_dir:03d}{wind:02d}KT 9999 {cloud} {t}/M02 Q{qnh} NOSIG"
            )
            cat = "MVFR" if ceiling and ceiling <= 3000 else "VFR"
            metar_rows.append((icao, m * 60, raw, wind_dir, round(wind * 0.514444, 2), 10000,
                               None if ceiling is None else round(ceiling * 0.3048), temp, -2, qnh, cat))  # fmt: skip
    out.append(
        "INSERT INTO core.metar (station, observed_at, raw_text, wind_dir_deg, wind_speed_ms, visibility_m, ceiling_m,"
        " temp_c, dewpoint_c, qnh_hpa, flight_category)\nSELECT v.station, f.anchor + v.off * interval '1 second',"
        " replace(v.raw, 'DDHHMMZ', to_char((f.anchor + v.off * interval '1 second') AT TIME ZONE 'UTC', 'DDHH24MI') || 'Z'),"
        " v.wdir, v.wspd, v.vis, v.ceil, v.temp, v.dew, v.qnh, v.cat\nFROM fixture f, (VALUES\n"
        + values(metar_rows)
        + "\n) AS v(station, off, raw, wdir, wspd, vis, ceil, temp, dew, qnh, cat);"
    )
    carbon_rows = [(m * 60, round(260 + 90 * math.sin(m / 40), 1)) for m in range(0, 121, 5)]
    out.append(
        "INSERT INTO ops.carbon_readings (ts, intensity_g_kwh, source)\nSELECT f.anchor + v.off * interval '1 second',"
        " v.i, 'curve' FROM fixture f, (VALUES\n" + values(carbon_rows) + "\n) AS v(off, i);"
    )
    out.append(
        f"INSERT INTO ops.carbon_mode (since, mode, reason, intensity_g_kwh, max_replicas) VALUES ({at(0)}, 'normal', 'startup', NULL, 3);"
    )
    checks = [("slot_coverage", "pass", 1.0, 0.95), ("snapshot_gap", "pass", 90, 120), ("ingest_lag", "pass", 5, 30),
              ("aircraft_count_range", "fail", counts[-1], 3000), ("null_position_rate", "pass", 0.0, 0.1),
              ("physical_bounds", "pass", 0.0, 0.005), ("staleness", "pass", 1, 30), ("credits_remaining", "pass", 250, 0)]  # fmt: skip
    out.append(
        "INSERT INTO ops.dq_results (checked_at, check_name, status, value, threshold, details)\n"
        "SELECT f.anchor + interval '1 hour', v.name, v.status, v.value, v.threshold,"
        " '{\"fixture\": true}'::jsonb FROM fixture f, (VALUES\n"
        + values(checks)
        + "\n) AS v(name, status, value, threshold);"
    )
    jobs = [
        ("flights_sessionizer", 5400, 7200, 120, 3),
        ("metar_fetch", -3600, 7200, 15, 1),
        ("collector_gap_check", 0, 7200, 0, 1),
    ]
    out.append(
        "INSERT INTO ops.job_runs (job, window_start, window_end, started_at, finished_at, status, rows_out)\n"
        "SELECT v.job, f.anchor + v.ws * interval '1 second', f.anchor + v.we * interval '1 second',"
        " f.anchor + v.we * interval '1 second', f.anchor + (v.we + v.dur) * interval '1 second', 'ok', v.rows\n"
        "FROM fixture f, (VALUES\n" + values(jobs) + "\n) AS v(job, ws, we, rows, dur);"
    )
    out.append(
        "INSERT INTO ref.callsign_routes (callsign, destination, n_flights, share, last_seen, source)\n"
        "SELECT v.cs, v.dest, 12, 1.0, (SELECT anchor FROM fixture)::date - 1, 'opensky' FROM (VALUES\n"
        + values(sorted(routes.items()))
        + "\n) AS v(cs, dest);"
    )
    out.append(
        "UPDATE ops.stream_state SET last_snapshot_time = (SELECT max(snapshot_time) FROM ops.ingest_batches);"
    )
    out.append("COMMIT;")
    out.append("-- The traffic aggregate (refreshing needs its own transaction).")
    out.append(
        "SELECT format('CALL refresh_continuous_aggregate(''agg.traffic_h3_15m'', %L::timestamptz, %L::timestamptz)',"
        " min(snapshot_time) - interval '15 minutes', max(snapshot_time) + interval '15 minutes')"
        " FROM ops.ingest_batches WHERE collector_id = 'fixture-01' \\gexec"
    )
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    fleet = build()
    out.write_text(write(fleet), encoding="utf-8", newline="\n")
    rows = sum(len(a.points) for a in fleet)
    print(f"wrote {out.name}: {len(fleet)} aircraft, {rows} state vectors")
