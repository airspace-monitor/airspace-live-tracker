from datetime import UTC, date, datetime

import pytest

from orchestrator.metar_backfill import flight_category, month_chunks, parse_csv, parse_raw

T = datetime(2026, 10, 1, 0, 20, tzinfo=UTC)

CSV = """station,valid,metar
LOWW,2026-10-01 00:20,LOWW 010020Z 15009KT CAVOK 15/07 Q1026 NOSIG
LZIB,2026-10-01 00:30,LZIB 010030Z 04006KT 020V090 CAVOK 14/07 Q1027 NOSIG
LHBP,2026-10-01 05:00,LHBP 010500Z VRB02KT 0300 FG VV001 M01/M01 Q1030=
LOWW,2026-10-01 06:00,null
"""


def test_a_cavok_report() -> None:
    m = parse_raw("LOWW", T, "LOWW 010020Z 15009KT CAVOK 15/07 Q1026 NOSIG")
    assert m.raw_text == "METAR LOWW 010020Z 15009KT CAVOK 15/07 Q1026 NOSIG"
    assert (m.wind_dir_deg, m.wind_speed_ms, m.gust_ms) == (150, 4.63, None)
    assert (m.visibility_m, m.ceiling_m, m.temp_c, m.dewpoint_c, m.qnh_hpa) == (
        10000,
        None,
        15,
        7,
        1026,
    )
    assert m.flight_category == "VFR"


def test_fog_with_vertical_visibility_and_minus_temperatures() -> None:
    m = parse_raw("LHBP", T, "LHBP 010500Z VRB02KT 0300 FG VV001 M01/M01 Q1030=")
    assert m.raw_text.endswith("Q1030")
    assert (m.wind_dir_deg, m.visibility_m, m.ceiling_m) == (None, 300, 30)
    assert (m.temp_c, m.dewpoint_c, m.flight_category) == (-1, -1, "LIFR")


def test_gusts_layers_and_the_lowest_ceiling() -> None:
    m = parse_raw(
        "LOWW", T, "SPECI LOWW 011420Z 29018G32KT 6000 -SHRA FEW015 BKN030 OVC012 11/09 Q1009"
    )
    assert m.raw_text.startswith("SPECI ")
    assert (m.wind_speed_ms, m.gust_ms) == (9.26, 16.46)
    assert (m.ceiling_m, m.flight_category) == (366, "MVFR")  # 1200 ft


def test_mps_wind_and_inches_altimeter_and_statute_miles() -> None:
    m = parse_raw("UUEE", T, "UUEE 010000Z 27005MPS 1 1/2SM BR OVC008 02/01 A2992")
    assert (m.wind_speed_ms, m.qnh_hpa) == (5.0, 1013.2)
    assert m.visibility_m == 2414  # 1.5 SM
    assert m.flight_category == "IFR"


def test_remarks_are_not_parsed() -> None:
    m = parse_raw("LOWW", T, "LOWW 010020Z 15009KT 9999 FEW040 15/07 Q1026 RMK BKN002")
    assert m.ceiling_m is None


@pytest.mark.parametrize(
    ("ceiling_ft", "vis_m", "cat"),
    [(None, None, None), (None, 10000, "VFR"), (3000, 10000, "MVFR"), (999, 10000, "IFR"),
     (5000, 1500, "LIFR"), (5000, 8000, "MVFR"), (400, None, "LIFR")],
)  # fmt: skip
def test_flight_category(ceiling_ft: int | None, vis_m: int | None, cat: str | None) -> None:
    assert flight_category(ceiling_ft, vis_m) == cat


def test_csv_rows_without_a_report_are_skipped() -> None:
    metars = parse_csv(CSV)
    assert [(m.station, m.observed_at.hour) for m in metars] == [
        ("LOWW", 0),
        ("LZIB", 0),
        ("LHBP", 5),
    ]


def test_month_chunks() -> None:
    start, end = datetime(2026, 10, 27, tzinfo=UTC), datetime(2026, 11, 25, 6, tzinfo=UTC)
    assert list(month_chunks(start, end)) == [
        (date(2026, 10, 27), date(2026, 11, 1)),
        (date(2026, 11, 1), date(2026, 11, 26)),
    ]
    one_day = (datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 2, tzinfo=UTC))
    assert list(month_chunks(*one_day)) == [(date(2026, 10, 1), date(2026, 10, 2))]


def test_429_is_retried_after_a_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    import io as _io
    import urllib.error
    import urllib.request

    from orchestrator import metar_backfill

    calls: list[str] = []

    class Ok:
        def __enter__(self):
            return _io.BytesIO(b"station,valid,metar\n")

        def __exit__(self, *a: object) -> None:
            return None

    def urlopen(req, timeout):  # noqa: ANN001
        calls.append(req.full_url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", None, None)  # type: ignore[arg-type]
        return Ok()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    waits: list[float] = []
    assert metar_backfill.fetch_csv("http://iem/x", sleep=waits.append) == "station,valid,metar\n"
    assert waits == [30.0, 60.0] and len(calls) == 3


def test_other_http_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error
    import urllib.request

    from orchestrator import metar_backfill

    def urlopen(req, timeout):  # noqa: ANN001
        raise urllib.error.HTTPError(req.full_url, 500, "boom", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError):
        metar_backfill.fetch_csv("http://iem/x", sleep=lambda s: None)
