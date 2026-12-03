"""Airspace briefing facts extractor, LLM writer, and number check (docs/07-llm.md)."""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib import resources
from statistics import median
from typing import Any

import psycopg

from airspace_common.timefmt import iso_z
from llm.client import LLMClient

PROMPT_VERSION = "briefing_v1"
TARGET_AIRPORTS = ("LOWW", "LZIB", "LHBP")

# Matches standalone numeric literals (not glued to letters like AUA478, FL100, A320, H3, p50,
# and not parts of ISO dates like 2026-11-03 or HH:MM times handled separately).
_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?Z?\b")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?\b")
_THOUSANDS_SPACE_RE = re.compile(r"(?<=\d)[\u00a0\u202f\u2009](?=\d{3}\b)")
_UNICODE_MINUS_RE = re.compile(r"[\u2212\u2011\u2013](?=\d)")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.-])[+-]?\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9_])")
_FACT_STRING_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])[+-]?\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9_])")


@dataclass(frozen=True, slots=True)
class BriefingDraft:
    content_md: str
    model: str
    prompt_version: str
    number_check: str  # "pass" | "fail"
    unmatched_numbers: tuple[str, ...]
    input_tokens: int | None
    output_tokens: int | None


def load_briefing_prompt() -> str:
    return (
        resources.files("llm.prompts").joinpath(f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    )


def _extract_fact_numbers_and_times(facts: Any) -> tuple[set[float], set[str]]:
    """Collect every numeric value and HH:MM(Z) timestamp appearing anywhere in `facts`."""
    numbers: set[float] = set()
    times: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            numbers.add(float(node))
            return
        if isinstance(node, str):
            for match in _TIME_RE.findall(node):
                times.add(match)
                times.add(match.rstrip("Z"))
                if not match.endswith("Z"):
                    times.add(match + "Z")
            # Also collect numbers embedded inside fact text like weather strings
            # ("IFR, wind 300° 11 m/s gusting 18 m/s") while stripping ISO dates/times first.
            scrubbed = _ISO_DATE_RE.sub(" ", node)
            scrubbed = _TIME_RE.sub(" ", scrubbed)
            for token in _FACT_STRING_NUMBER_RE.findall(scrubbed):
                with contextlib.suppress(ValueError):
                    numbers.add(float(token.replace(",", "")))
            return
        if isinstance(node, Mapping):
            for value in node.values():
                walk(value)
            return
        if isinstance(node, Sequence):
            for item in node:
                walk(item)

    walk(facts)
    return numbers, times


def _matches_fact_number(candidate: float, fact_numbers: set[float]) -> bool:
    for ref in fact_numbers:
        variants = (
            ref,
            round(ref, 0),
            round(ref, 1),
            abs(ref),
            round(abs(ref), 0),
            round(abs(ref), 1),
        )
        if any(abs(candidate - v) <= 1e-9 for v in variants):
            return True
    return False


def check_numbers(text: str, facts: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Verify every number in `text` appears in `facts` (exact, or rounded to 0 or 1 decimals).

    Implements the deterministic number check in `docs/07-llm.md#1--airspace-briefing`:
    - ignores alphanumeric identifiers (e.g. `AUA478`, `FL100`, `H3`, `A320`);
    - ignores ISO dates and `HH:MM`/`HH:MMZ` times that appear in `facts`;
    - strips thousands separators, `%` and `+` before numeric comparison.
    """
    if not text or not text.strip():
        return False, ["<empty>"]
    fact_numbers, fact_times = _extract_fact_numbers_and_times(facts)

    # Normalise Unicode thousands spaces (e.g. U+202F in "9 876") and Unicode minus signs.
    normalised = _THOUSANDS_SPACE_RE.sub("", text)
    normalised = _UNICODE_MINUS_RE.sub("-", normalised)

    # Remove ISO dates first, then check every HH:MM(Z) time against `fact_times`.
    scrubbed = _ISO_DATE_RE.sub(" ", normalised)
    unmatched: list[str] = []

    def _check_time(match: re.Match[str]) -> str:
        token = match.group(0)
        if token not in fact_times:
            unmatched.append(token)
        return " "

    scrubbed = _TIME_RE.sub(_check_time, scrubbed)

    for raw in _NUMBER_RE.findall(scrubbed):
        normalised = raw.replace(",", "").lstrip("+")
        try:
            value = float(normalised)
        except ValueError:
            continue
        if not _matches_fact_number(value, fact_numbers):
            unmatched.append(raw)

    return len(unmatched) == 0, unmatched


def _format_weather(row: tuple[Any, ...]) -> str:
    _, flight_cat, wind_dir, wind_speed, gust, visibility, temp_c = row
    parts: list[str] = [str(flight_cat or "unknown")]
    if wind_speed is not None:
        wind_bits = (
            f"wind {int(wind_dir)}° {round(float(wind_speed), 1)} m/s"
            if wind_dir is not None
            else f"wind {round(float(wind_speed), 1)} m/s"
        )
        if gust is not None:
            wind_bits += f" gusting {round(float(gust), 1)} m/s"
        parts.append(wind_bits)
    if visibility is not None and int(visibility) < 10000:
        parts.append(f"visibility {int(visibility)} m")
    if temp_c is not None:
        parts.append(f"{round(float(temp_c), 1)} °C")
    return ", ".join(parts)


def extract_facts(
    conn: psycopg.Connection[Any],
    window_start: datetime,
    window_end: datetime,
) -> dict[str, Any]:
    """Compute the grounded briefing facts JSON for `[window_start, window_end)`."""
    start = window_start.astimezone(UTC)
    end = window_end.astimezone(UTC)

    # 1. Airborne aircraft at the latest snapshot in/up to the window.
    snap_row = conn.execute(
        """
        SELECT max(snapshot_time)
        FROM raw.state_vectors
        WHERE snapshot_time > %s - interval '30 minutes'
          AND snapshot_time <= %s
        """,
        (start, end),
    ).fetchone()
    latest_snap = snap_row[0] if snap_row else None
    aircraft_now = 0
    if latest_snap is not None:
        count_row = conn.execute(
            """
            SELECT count(*)::int
            FROM raw.state_vectors
            WHERE snapshot_time = %s
              AND lat IS NOT NULL AND lon IS NOT NULL
              AND on_ground IS NOT TRUE
            """,
            (latest_snap,),
        ).fetchone()
        aircraft_now = int(count_row[0]) if count_row and count_row[0] is not None else 0

    # 2. Typical aircraft count for this hour-of-week over the prior 28 days (via ingest batches).
    how = (end.isoweekday() - 1) * 24 + end.hour
    hist_rows = conn.execute(
        """
        SELECT n_states
        FROM ops.ingest_batches
        WHERE query_kind = 'states_global'
          AND http_status = 200
          AND snapshot_time >= %s - interval '28 days'
          AND snapshot_time < %s
          AND ((extract(isodow FROM snapshot_time AT TIME ZONE 'UTC')::int - 1) * 24
               + extract(hour FROM snapshot_time AT TIME ZONE 'UTC')::int) = %s
          AND n_states > 0
        """,
        (end, start, how),
    ).fetchall()
    vs_typical_pct: float | None = None
    if hist_rows and aircraft_now > 0:
        typical = float(median(int(r[0]) for r in hist_rows))
        if typical > 0:
            vs_typical_pct = round(((aircraft_now - typical) / typical) * 100.0, 1)

    # 3. Top 3 anomaly_start clusters in the window with nearest large airport + country.
    anomaly_rows = conn.execute(
        """
        SELECT e.payload->>'direction' AS direction,
               (e.payload->>'z')::double precision AS z,
               e.title,
               co.name AS country_name,
               (
                 SELECT a.name || ' (' || a.icao || ')'
                 FROM ref.airports a
                 WHERE a.type = 'large_airport'
                   AND e.lon IS NOT NULL AND e.lat IS NOT NULL
                 ORDER BY a.geom <-> ST_SetSRID(ST_MakePoint(e.lon, e.lat), 4326)::geography
                 LIMIT 1
               ) AS nearest_airport
        FROM core.events e
        LEFT JOIN ref.h3_r4_country hc ON hc.h3_r4 = e.h3_r4
        LEFT JOIN ref.countries co ON co.iso_a2 = hc.iso_a2
        WHERE e.kind = 'anomaly_start'
          AND e.ts >= %s AND e.ts < %s
        ORDER BY abs(coalesce((e.payload->>'z')::double precision, 0)) DESC
        LIMIT 3
        """,
        (start, end),
    ).fetchall()
    top_anomalies: list[dict[str, Any]] = []
    for direction, z_val, title, country, nearest_airport in anomaly_rows:
        if nearest_airport and country:
            area = f"near {nearest_airport}, {country}"
        elif country:
            area = str(country)
        else:
            area = str(title)
        top_anomalies.append(
            {
                "area": area,
                "direction": str(direction or "high"),
                "z": round(float(z_val), 1) if z_val is not None else 0.0,
                "persistent": True,
            }
        )

    # 4. Notable events (non-anomaly alerts/warnings) in the window.
    event_rows = conn.execute(
        """
        SELECT kind, airport_icao, callsign, ts, title
        FROM core.events
        WHERE ts >= %s AND ts < %s
          AND kind IN (
            'squawk_7500', 'squawk_7600', 'squawk_7700',
            'go_around', 'collector_gap', 'dq_fail'
          )
        ORDER BY ts DESC
        LIMIT 5
        """,
        (start, end),
    ).fetchall()
    events: list[dict[str, Any]] = []
    for kind, airport_icao, callsign, ts, title in event_rows:
        item: dict[str, Any] = {
            "kind": str(kind),
            "ts": ts.astimezone(UTC).strftime("%H:%MZ"),
            "title": str(title),
        }
        if airport_icao:
            item["airport"] = str(airport_icao)
        if callsign:
            item["callsign"] = str(callsign)
        events.append(item)

    # 5. Latest METAR per target airport.
    metar_rows = conn.execute(
        """
        SELECT DISTINCT ON (station)
               station, flight_category, wind_dir_deg, wind_speed_ms, gust_ms, visibility_m, temp_c
        FROM core.metar
        WHERE station = ANY(%s)
          AND observed_at <= %s
          AND observed_at >= %s - interval '3 hours'
        ORDER BY station, observed_at DESC
        """,
        (list(TARGET_AIRPORTS), end, end),
    ).fetchall()
    weather: dict[str, str] = {str(row[0]): _format_weather(row) for row in metar_rows}

    # 6. Inbound arrivals expected in the next 60 minutes per target airport.
    arr_rows = conn.execute(
        """
        WITH latest AS (
          SELECT DISTINCT ON (flight_id) flight_id, airport_icao, eta_p50
          FROM ml.eta_predictions
          WHERE predicted_at >= %s - interval '10 minutes'
            AND predicted_at <= %s
          ORDER BY flight_id, predicted_at DESC
        )
        SELECT l.airport_icao, count(*)::int
        FROM latest l
        JOIN core.flights f ON f.flight_id = l.flight_id
        WHERE f.arrived_at IS NULL
          AND l.eta_p50 >= %s
          AND l.eta_p50 <= %s + interval '60 minutes'
        GROUP BY l.airport_icao
        """,
        (end, end, end, end),
    ).fetchall()
    arrivals_next_hour = {code: 0 for code in TARGET_AIRPORTS}
    for code, count in arr_rows:
        if code in arrivals_next_hour:
            arrivals_next_hour[str(code)] = int(count)

    # 7. Worst recent data quality status.
    dq_row = conn.execute(
        """
        SELECT status FROM (
          SELECT DISTINCT ON (check_name) check_name, status
          FROM ops.dq_results
          ORDER BY check_name, checked_at DESC
        ) latest
        ORDER BY array_position(ARRAY['fail', 'warn', 'pass']::text[], status) NULLS LAST
        LIMIT 1
        """
    ).fetchone()
    data_quality = str(dq_row[0]) if dq_row and dq_row[0] is not None else "unknown"

    window_label = f"{start.strftime('%Y-%m-%dT%H:%MZ')}/{end.strftime('%H:%MZ')}"
    facts: dict[str, Any] = {
        "window": window_label,
        "aircraft_now": aircraft_now,
        "vs_typical_pct": vs_typical_pct,
        "top_anomalies": top_anomalies,
        "events": events,
        "weather": weather,
        "arrivals_next_hour": arrivals_next_hour,
        "data_quality": data_quality,
    }
    return facts


def generate_briefing(
    client: LLMClient,
    *,
    facts: Mapping[str, Any],
    model: str,
) -> BriefingDraft:
    """Ask the LLM to turn `facts` into a short briefing and run the deterministic number check."""
    system_prompt = load_briefing_prompt()
    user_message = (
        "Write the airspace briefing strictly from this facts JSON:\n\n"
        f"```json\n{json.dumps(facts, indent=2, sort_keys=True)}\n```"
    )
    completion = client.complete(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        max_tokens=2048,
    )
    passed, unmatched = check_numbers(completion.content, facts)
    return BriefingDraft(
        content_md=completion.content,
        model=completion.model or model,
        prompt_version=PROMPT_VERSION,
        number_check="pass" if passed else "fail",
        unmatched_numbers=tuple(unmatched),
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
    )


def next_briefing_time(window_end: datetime) -> str:
    """Next scheduled briefing timestamp (1 hour after window_end + 1 min run offset)."""
    return iso_z(window_end.astimezone(UTC) + timedelta(minutes=61), "seconds")
