"""`metar_backfill` (docs/04-pipelines.md#metar_backfill): historical METARs from the Iowa
Environmental Mesonet (IEM) ASOS archive.

Manual only, for the period before `metar_fetch` started (aviationweather.gov keeps 15 days).
For the target airports it downloads IEM's CSV month by month (routine and special reports),
parses each raw report into the same SI fields as `metar_fetch`, and inserts the reports of
`[window_start, window_end)` with `ON CONFLICT DO NOTHING`: a report `metar_fetch` already stored
is kept, and a rerun writes nothing.

Everything comes from the raw text, because IEM's columns are rounded US units: wind (KT or
MPS), visibility (`visibility_from_raw`, statute miles as a fallback), the lowest BKN/OVC/VV
base, temperature and dew point (`M` = minus), QNH (`Q` hPa or `A` inHg). The flight category
uses the usual thresholds (ceiling 500/1000/3000 ft, visibility 1/3/5 SM), as aviationweather.gov
does. Raw text is stored with its `METAR`/`SPECI` prefix, like `metar_fetch` stores it.
"""

import csv
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, date, datetime, timedelta

import psycopg
from dagster import Config, OpExecutionContext, job, op

from airspace_common.settings import JobsSettings
from orchestrator.job_runs import recorded_run
from orchestrator.metar import (
    CEILING_COVERS,
    FT_TO_M,
    KT_TO_MS,
    SM_TO_M,
    UPSERT_SQL,
    Metar,
    target_stations,
    visibility_from_raw,
)

USER_AGENT = "airspace-monitor metar_backfill"
TIMEOUT_S = 120
MAX_WINDOW = timedelta(days=400)
# IEM answers back-to-back requests with 429: wait between months, and back off on a 429.
REQUEST_GAP_S = 10.0
RETRY_WAITS_S = (30.0, 60.0, 120.0)
MS_TO_MS = 1.0
INHG_TO_HPA = 33.8639

INSERT_SQL = UPSERT_SQL.split("ON CONFLICT")[0] + "ON CONFLICT (station, observed_at) DO NOTHING"

WIND = re.compile(r"^(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?(KT|MPS)$")
CLOUD = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)")
TEMP = re.compile(r"^(M?\d{2})/(M?\d{2})?$")
QNH = re.compile(r"^([QA])(\d{4})$")
VIS_SM = re.compile(r"^(?:(\d+) )?(\d+)(?:/(\d+))?SM$")


def _signed(value: str) -> float:
    return -float(value[1:]) if value.startswith("M") else float(value)


def parse_raw(station: str, observed_at: datetime, raw: str) -> Metar:
    """One raw METAR/SPECI in SI units (fields it does not contain are None)."""
    text = raw.strip().rstrip("=").strip()
    if not text.startswith(("METAR ", "SPECI ")):
        text = f"METAR {text}"
    tokens = text.split()
    wind_dir = wind = gust = None
    ceiling_ft: int | None = None
    temp = dew = qnh = None
    vis_sm: float | None = None
    for i, tok in enumerate(tokens):
        if tok == "RMK":
            break
        if (m := WIND.match(tok)) and wind is None:
            factor = KT_TO_MS if m.group(4) == "KT" else MS_TO_MS
            wind_dir = None if m.group(1) == "VRB" else int(m.group(1))
            wind = round(int(m.group(2)) * factor, 2)
            gust = round(int(m.group(3)) * factor, 2) if m.group(3) else None
        elif (m := CLOUD.match(tok)) and m.group(1) in CEILING_COVERS and m.group(2) != "///":
            base = int(m.group(2)) * 100
            ceiling_ft = base if ceiling_ft is None else min(ceiling_ft, base)
        elif (m := TEMP.match(tok)) and temp is None:
            temp = _signed(m.group(1))
            dew = _signed(m.group(2)) if m.group(2) else None
        elif (m := QNH.match(tok)) and qnh is None:
            value = int(m.group(2))
            qnh = float(value) if m.group(1) == "Q" else round(value / 100 * INHG_TO_HPA, 1)
        elif tok.endswith("SM") and vis_sm is None:
            joined = f"{tokens[i - 1]} {tok}" if tokens[i - 1].isdigit() else tok
            if m := VIS_SM.match(joined):
                whole = float(m.group(1) or 0)
                num, den = float(m.group(2)), float(m.group(3) or 1)
                vis_sm = whole + num / den
    vis = visibility_from_raw(text)
    if vis is None and vis_sm is not None:
        vis = round(vis_sm * SM_TO_M)
    ceiling = None if ceiling_ft is None else round(ceiling_ft * FT_TO_M)
    return Metar(
        station=station,
        observed_at=observed_at,
        raw_text=text,
        wind_dir_deg=wind_dir,
        wind_speed_ms=wind,
        gust_ms=gust,
        visibility_m=vis,
        ceiling_m=ceiling,
        temp_c=temp,
        dewpoint_c=dew,
        qnh_hpa=qnh,
        flight_category=flight_category(ceiling_ft, vis),
    )


def flight_category(ceiling_ft: int | None, visibility_m: int | None) -> str | None:
    """VFR / MVFR / IFR / LIFR from the ceiling (ft) and visibility (m); None without either."""
    if ceiling_ft is None and visibility_m is None:
        return None
    vis_sm = None if visibility_m is None else visibility_m / SM_TO_M
    ceil = float("inf") if ceiling_ft is None else ceiling_ft
    vis = float("inf") if vis_sm is None else vis_sm
    if ceil < 500 or vis < 1:
        return "LIFR"
    if ceil < 1000 or vis < 3:
        return "IFR"
    if ceil <= 3000 or vis <= 5:
        return "MVFR"
    return "VFR"


def month_chunks(start: datetime, end: datetime) -> Iterator[tuple[date, date]]:
    """`[day1, day2)` date ranges of at most a calendar month covering the window (IEM's day2 is
    exclusive)."""
    day = start.astimezone(UTC).date()
    last = (end.astimezone(UTC) - timedelta(microseconds=1)).date()
    while day <= last:
        next_month = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
        stop = min(next_month, last + timedelta(days=1))
        yield day, stop
        day = stop


def iem_url(base_url: str, stations: Sequence[str], day1: date, day2: date) -> str:
    params: list[tuple[str, str | int]] = [("station", s) for s in stations]
    params += [
        ("data", "metar"),
        ("year1", day1.year), ("month1", day1.month), ("day1", day1.day),
        ("year2", day2.year), ("month2", day2.month), ("day2", day2.day),
        ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"), ("elev", "no"),
        ("missing", "null"), ("trace", "null"), ("direct", "no"),
        ("report_type", 3), ("report_type", 4),
    ]  # fmt: skip
    return f"{base_url}?{urllib.parse.urlencode(params)}"


def parse_csv(text: str) -> list[Metar]:
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        raw, valid, station = row.get("metar"), row.get("valid"), row.get("station")
        if not raw or raw == "null" or not valid or not station:
            continue
        observed = datetime.strptime(valid, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        out.append(parse_raw(station.upper(), observed, raw))
    return out


def fetch_csv(url: str, sleep: Callable[[float], None] = time.sleep) -> str:
    """GETs one CSV, waiting and retrying on 429 (Retry-After when IEM sends one)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for wait in (*RETRY_WAITS_S, None):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or wait is None:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            sleep(float(retry_after) if retry_after and retry_after.isdigit() else wait)
    raise AssertionError("unreachable")


def insert(conn: psycopg.Connection, metars: Iterable[Metar]) -> int:
    written = 0
    with conn.cursor() as cur:
        for m in metars:
            cur.execute(INSERT_SQL, m.__dict__)
            written += cur.rowcount
    return written


def backfill(
    conn: psycopg.Connection, base_url: str, start: datetime, end: datetime
) -> dict[str, int]:
    if not start < end <= start + MAX_WINDOW:
        raise ValueError(f"window must be non-empty and at most {MAX_WINDOW.days} days")
    stations = target_stations(conn)
    wanted = set(stations)
    parsed = written = 0
    for i, (day1, day2) in enumerate(month_chunks(start, end)):
        if i:
            time.sleep(REQUEST_GAP_S)
        metars = {
            (m.station, m.observed_at): m
            for m in parse_csv(fetch_csv(iem_url(base_url, stations, day1, day2)))
            if m.station in wanted and start <= m.observed_at < end
        }
        parsed += len(metars)
        written += insert(conn, metars.values())
    return {"reports": parsed, "written": written}


class BackfillWindow(Config):
    """The explicit `[window_start, window_end)` (ISO 8601 with a UTC offset)."""

    window_start: str
    window_end: str


@op
def metar_backfill_op(context: OpExecutionContext, config: BackfillWindow) -> None:
    start = datetime.fromisoformat(config.window_start)
    end = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    with recorded_run(settings, "metar_backfill", start, end) as run:
        stats = backfill(run.conn, settings.metar_backfill_url, start, end)
        run.rows_out = stats["written"]
    context.log.info(f"{stats}")


@job(description="Manual: load historical METARs for the target airports from IEM.")
def metar_backfill() -> None:
    metar_backfill_op()
