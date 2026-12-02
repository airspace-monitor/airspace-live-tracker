"""Load an ETA model and turn one feature row into p10/p50/p90 touchdown times.

Training writes the three LightGBM boosters, `features.json`, `categories.json` and
`metrics.json`. Serving reads exactly those files; this module deliberately has no database or
HTTP code so the stream-worker and tests can use it directly.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import lightgbm as lgb


@dataclass(frozen=True, slots=True)
class EtaInput:
    """One inbound-candidate feature row, in the training feature order names."""

    flight_id: str
    icao24: str
    airport_icao: str
    snapshot_time: datetime
    distance_km: float
    ground_speed_ms: float | None
    baro_altitude_m: float | None
    height_above_airport_m: float | None
    vertical_rate_ms: float | None
    track_diff_deg: float | None
    hour_of_day: int
    day_of_week: int
    wind_dir_deg: float | None
    wind_speed_ms: float | None
    visibility_m: float | None
    ceiling_m: float | None
    flight_category: str | None
    typecode: str | None
    distance_band: str


@dataclass(frozen=True, slots=True)
class EtaPrediction:
    flight_id: str
    icao24: str
    airport_icao: str
    predicted_at: datetime
    eta_p10: datetime
    eta_p50: datetime
    eta_p90: datetime
    distance_km: float
    model_version: str


class EtaModel:
    """Three quantile boosters plus the categorical encoding they were trained with."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.features: list[str] = json.loads((directory / "features.json").read_text())
        self.categories: dict[str, list[str]] = json.loads(
            (directory / "categories.json").read_text()
        )
        metrics_path = directory / "metrics.json"
        metrics = json.loads(metrics_path.read_text()) if metrics_path.exists() else {}
        self.model_version = str(metrics.get("model_version", "eta@local"))
        self._boosters = {
            quantile: lgb.Booster(model_file=str(directory / f"eta_p{quantile}.txt"))
            for quantile in (10, 50, 90)
        }

    def _row(self, row: EtaInput) -> list[float]:
        values: list[float] = []
        for feature in self.features:
            value = getattr(row, feature, None)
            if feature in self.categories:
                encoded = self.categories[feature]
                try:
                    values.append(float(encoded.index(str(value))))
                except ValueError:
                    unknown = "unknown" if "unknown" in encoded else encoded[0]
                    values.append(float(encoded.index(unknown)))
            else:
                values.append(float("nan") if value is None else float(value))
        return values

    def predict(self, row: EtaInput) -> EtaPrediction:
        values = self._row(row)
        seconds = {
            quantile: max(0.0, float(booster.predict([values])[0]))
            for quantile, booster in self._boosters.items()
        }
        p10 = min(seconds[10], seconds[50], seconds[90])
        p50 = sorted(seconds.values())[1]
        p90 = max(seconds.values())
        return EtaPrediction(
            flight_id=row.flight_id,
            icao24=row.icao24,
            airport_icao=row.airport_icao,
            predicted_at=row.snapshot_time,
            eta_p10=row.snapshot_time + timedelta(seconds=p10),
            eta_p50=row.snapshot_time + timedelta(seconds=p50),
            eta_p90=row.snapshot_time + timedelta(seconds=p90),
            distance_km=row.distance_km,
            model_version=self.model_version,
        )


def load_model(directory: Path | None) -> EtaModel | None:
    """Return None when no model is installed, so the live map never fails on ETA absence."""
    if directory is None:
        return None
    required = ("eta_p10.txt", "eta_p50.txt", "eta_p90.txt", "features.json", "categories.json")
    if not all((directory / name).exists() for name in required):
        return None
    return EtaModel(directory)


def load_mlflow_champion(tracking_uri: str | None, model_name: str = "eta") -> EtaModel | None:
    """Download `models:/<name>@champion` and load it; None when MLflow has no champion."""
    if not tracking_uri:
        return None
    try:
        import mlflow

        mlflow.set_tracking_uri(tracking_uri)
        artifact_dir = mlflow.artifacts.download_artifacts(f"models:/{model_name}@champion")
    except Exception:
        return None
    return load_model(Path(artifact_dir))


def row_from_mapping(
    *, mapping: dict[str, Any], flight_id: str, icao24: str, airport_icao: str, at: datetime
) -> EtaInput:
    """Build the input from the stream-worker's raw SQL mapping."""
    return EtaInput(
        flight_id=flight_id,
        icao24=icao24,
        airport_icao=airport_icao,
        snapshot_time=at,
        distance_km=float(mapping["distance_km"]),
        ground_speed_ms=mapping.get("ground_speed_ms"),
        baro_altitude_m=mapping.get("baro_altitude_m"),
        height_above_airport_m=mapping.get("height_above_airport_m"),
        vertical_rate_ms=mapping.get("vertical_rate_ms"),
        track_diff_deg=mapping.get("track_diff_deg"),
        hour_of_day=int(mapping["hour_of_day"]),
        day_of_week=int(mapping["day_of_week"]),
        wind_dir_deg=mapping.get("wind_dir_deg"),
        wind_speed_ms=mapping.get("wind_speed_ms"),
        visibility_m=mapping.get("visibility_m"),
        ceiling_m=mapping.get("ceiling_m"),
        flight_category=mapping.get("flight_category"),
        typecode=mapping.get("typecode"),
        distance_band=str(mapping["distance_band"]),
    )
