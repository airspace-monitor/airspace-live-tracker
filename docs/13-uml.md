# 13 · UML diagrams

Class and sequence diagrams for the main use cases. The Mermaid diagrams on this page render on
GitHub. The older PlantUML sources sit in [`diagrams/`](diagrams/):

- [use-cases](diagrams/use-cases.puml)
- [components](diagrams/components.puml)
- [collect → map](diagrams/seq-collect-to-map.puml)
- [chat](diagrams/seq-chat.puml)

Names match the code. Fields and methods are the ones that matter for each use case, not every
member.

| Use case | Class diagram | Sequence diagram |
|---|---|---|
| Collect positions and show them live | — | [collect → map](diagrams/seq-collect-to-map.puml) |
| Turn positions into flights and arrival ETAs | [§2](#2--flights-and-eta-serving) | [§5](#5--sequence-eta-model-exchange-mlflow-champion) |
| Run in eco mode under a dirty carbon signal | [§1](#1--carbon-aware-operations) | [§3](#3--sequence-eco-mode-and-the-latency-guardrail) |
| Defer a daily job to a greener hour | [§1](#1--carbon-aware-operations) | [§4](#4--sequence-carbon-aware-deferral-of-a-daily-job) |
| Ask a question in plain language | — | [chat](diagrams/seq-chat.puml) |

## 1 · Carbon-aware operations

[ADR-0006](adr/0006-carbon-aware-operations.md). Three processes share one signal:

- `carbon-signal` serves the simulated intensity.
- `carbon-controller` sets the service profile.
- The Dagster sensor shifts deferrable jobs.

Every job run measures its energy through `recorded_run`.

```mermaid
classDiagram
  direction LR

  namespace carbon_signal {
    class CarbonSignalApp {
      <<FastAPI>>
      +GET /v1/intensity(at)
      +GET /v1/forecast(hours)
      +PUT /v1/override(OverrideRequest)
      +DELETE /v1/override()
    }
    class Override {
      +intensity_g_kwh: float
      +until: datetime
    }
    class curve {
      <<module>>
      +intensity(t, seed) float
      +simulated_time(t, epoch, scale) datetime
    }
  }

  namespace carbon_controller {
    class Controller {
      -machine: ModeMachine
      -kube: Kube
      -max_replicas: int
      +tick(now)
      +probe() list~Probe~
      +check_mode(now)
      +check_guardrail(now)
      +record_energy(now)
      +read_requests(now, pods)
      +apply(now, mode, replicas, reason, intensity)
    }
    class ModeMachine {
      +mode: str  normal | eco
      +pending_since: datetime
      +feed(at, intensity) str
    }
    class Kube {
      +max_replicas(hpa) int
      +set_max_replicas(hpa, n)
      +pod_metrics() dict
      +pods() list
    }
    class Probe {
      +slo: str
      +ok: bool
      +value: float
    }
    class ControllerSettings {
      +hpa_name = public-api
      +normal_max_replicas = 3
      +eco_max_replicas = 1
    }
  }

  namespace orchestrator {
    class carbon_deferral_sensor {
      <<Dagster sensor>>
      +evaluate(context) SensorResult
      +should_launch(now, deadline, current, forecast) (bool, str)
    }
    class Deferrable {
      +job: JobDefinition
      +daily_at: time
      +deadline: timedelta = 12 h
      +config(tick) dict
    }
    class recorded_run {
      <<context manager>>
      +recorded_run(settings, job, start, end, meter, nominal) Run
    }
    class Run {
      +conn: Connection
      +rows_out: int
    }
    class EnergyMeter {
      <<interface>>
      +start()
      +stop() float
    }
    class CodeCarbonMeter {
      +watts_per_core: float
      +start()
      +stop() float  kWh
    }
  }

  CarbonSignalApp --> Override : holds 0..1
  CarbonSignalApp ..> curve : computes from
  Controller *-- ModeMachine
  Controller o-- Kube : 0..1, in cluster
  Controller ..> Probe : creates
  Controller ..> ControllerSettings
  Controller ..> CarbonSignalApp : GET /v1/intensity
  carbon_deferral_sensor o-- "3" Deferrable : backup, baseline_recompute, routes_refresh
  carbon_deferral_sensor ..> CarbonSignalApp : GET intensity + forecast
  recorded_run ..> Run : yields
  recorded_run ..> EnergyMeter : measures with
  EnergyMeter <|.. CodeCarbonMeter
```

What each part writes:

| Writer | Table | Contents |
|---|---|---|
| `Controller` | `ops.carbon_mode` | mode changes and caps |
| `Controller` | `ops.slo_probes` | every 30 s |
| `Controller` | `ops.service_energy` | pod CPU → kWh → gCO₂e, plus requests, every 5 min |
| `recorded_run` | `ops.job_runs` | per run: `energy_kwh × intensity_g_kwh = gco2e`, and for deferred runs `nominal_at` and `nominal_intensity_g_kwh` |

The Sustainability dashboard reads all of these.

## 2 · Flights and ETA serving

Raw 90-second positions become flights in `flights_sessionizer`. Inbound flights get p10/p50/p90
touchdown estimates in the stream-worker. Training and serving share `ml.eta.features`
([06](06-ml.md#2--arrival-time-eta)).

```mermaid
classDiagram
  direction LR

  class Point {
    +t: datetime
    +callsign: str
    +lat: float
    +lon: float
    +baro_altitude_m: float
    +geo_altitude_m: float
    +on_ground: bool
    +altitude_m() float
  }
  class Airport {
    +icao: str
    +lat: float
    +lon: float
    +elevation_m: float
  }
  class Flight {
    +flight_id: UUID
    +first_seen: datetime
    +last_seen: datetime
    +status: active | landed | lost
    +finalized: bool
    +dep_icao / arr_icao: str
    +arr_source: observed | opensky
    +arrived_at: datetime
    +arrival_method: str
  }
  class Sessionizer {
    +airports: Airport[]
    +qnh: QnhLookup
    +feed(flight, points) Flight[]
    +close(flight, last)
  }
  class features {
    <<module ml.eta.features>>
    +distance_km(...) float
    +bearing_deg(...) float
    +is_inbound_candidate(...) bool
    +height_above_airport_m(...) float
  }
  class EtaInput {
    +flight_id: str
    +airport_icao: str
    +distance_km: float
    +ground_speed_ms: float
    +height_above_airport_m: float
    +track_diff_deg: float
    +wind, visibility, ceiling
    +typecode: str
  }
  class EtaModel {
    +model_version: str
    +predict(EtaInput) EtaPrediction
    +predict_frame(df) (p10, p50, p90)
  }
  class EtaPrediction {
    +flight_id: str
    +airport_icao: str
    +eta_p10 / eta_p50 / eta_p90: datetime
    +distance_km: float
    +model_version: str
  }
  class predictor {
    <<module ml.eta.predictor>>
    +load_mlflow_champion(uri, name) EtaModel
    +load_model(dir) EtaModel
  }

  Sessionizer ..> Point : consumes, ordered by time
  Sessionizer o-- Airport : target airports
  Sessionizer ..> Flight : opens, closes, finalises
  EtaInput ..> features : built with
  EtaModel ..> EtaInput : reads
  EtaModel ..> EtaPrediction : returns
  predictor ..> EtaModel : loads champion, else file fallback
```

Where these live:

- `Flight` is a row of `core.flights`.
- `EtaPrediction` rows go to `ml.eta_predictions`.
- public-api serves them on `/arrivals` and in the aircraft card.

## 3 · Sequence: eco mode and the latency guardrail

```mermaid
sequenceDiagram
  autonumber
  participant Op as Operator (demo)
  participant Sig as carbon-signal
  participant Ctl as carbon-controller
  participant K8s as Kubernetes API (HPA public-api)
  participant DB as PostgreSQL (ops.*)
  participant Dag as Dagster schedules

  Op->>Sig: PUT /v1/override {intensity_g_kwh: 420}
  loop every minute
    Ctl->>Sig: GET /v1/intensity
    Sig-->>Ctl: 420 (dirty > 350)
    Ctl->>Ctl: ModeMachine.feed(): dirty, but held < 10 min
  end
  Note over Ctl: dirty for 10 min in a row (no flapping)
  Ctl->>K8s: PATCH maxReplicas = 1
  Ctl->>DB: INSERT ops.carbon_mode (eco, signal, 420, 1)
  Dag->>DB: read current mode
  Note over Dag: dq_checks every 3 h, briefing hourly
  loop every 30 s
    Ctl->>Ctl: probe ingest, freshness, live_fast
    Ctl->>DB: INSERT ops.slo_probes
  end
  alt p95(live_fast) over 5 min > 500 ms
    Ctl->>K8s: PATCH maxReplicas = 3
    Ctl->>DB: INSERT ops.carbon_mode (eco, slo_guardrail)
  end
  Op->>Sig: PUT /v1/override {intensity_g_kwh: 150}
  Note over Ctl: not dirty for 10 min
  Ctl->>K8s: PATCH maxReplicas = 3
  Ctl->>DB: INSERT ops.carbon_mode (normal, signal, 150, 3)
```

Without an override the same steps follow the simulated daily curve. A deploy re-applies the
HPA manifest with a maximum of 3, and the controller puts its current cap back within a minute.

## 4 · Sequence: carbon-aware deferral of a daily job

```mermaid
sequenceDiagram
  autonumber
  participant Sen as carbon_deferral_sensor
  participant Sig as carbon-signal
  participant Dag as Dagster run queue
  participant Job as baseline_recompute
  participant CC as CodeCarbonMeter
  participant DB as PostgreSQL

  Note over Sen: nominal tick 02:00 UTC, deadline 14:00 UTC
  loop every few minutes until launched
    Sen->>Sig: GET /v1/intensity + /v1/forecast
    Sig-->>Sen: now 366, forecast min 197 at 12:00
    Sen->>Sen: should_launch(now, deadline, current, forecast)
    Note right of Sen: (False, waiting for 12:00 ...)
  end
  Sen->>Sig: GET /v1/intensity
  Sig-->>Sen: 197, the greenest hour left
  Sen->>Dag: RunRequest(run_key=job:02:00, tag carbon/nominal_at)
  Dag->>Job: start
  Job->>CC: start()
  Job->>DB: recompute the baseline (one transaction)
  Job->>CC: stop() → energy_kwh
  Job->>DB: INSERT ops.job_runs (energy_kwh, intensity 197, gco2e, nominal_at 02:00, nominal intensity 366)
  Note over DB: dashboard: avoided = energy × (366 − 197)
```

If the signal is unreachable, the run starts at `deadline − 2 h` at the latest (fail-safe).
On the VM, 30 Nov to 2 Dec: `baseline_recompute` and `routes_refresh` ran at about
197 g/kWh instead of 249–366.

## 5 · Sequence: ETA model exchange (MLflow champion)

```mermaid
sequenceDiagram
  autonumber
  participant Tr as train_eta (weekly, Sun 03:00)
  participant DB as PostgreSQL
  participant ML as MLflow registry
  participant SW as stream-worker
  participant API as public-api /arrivals

  Tr->>DB: extract features day by day (bounded windows)
  Tr->>Tr: fit p10/p50/p90 LightGBM, calibrate interval
  Tr->>ML: log run, metrics, artifact
  alt p50 MAE < B1 and < champion on the same hold-out
    Tr->>ML: set alias eta@champion
    Tr->>DB: INSERT ops.model_runs (promoted)
  else not better
    Tr->>DB: INSERT ops.model_runs (not promoted)
  end
  loop every 10 min
    SW->>ML: load models:/eta@champion
    ML-->>SW: model (or none: keep the current or file fallback)
  end
  loop every new snapshot
    SW->>SW: inbound candidates → EtaModel.predict_frame
    SW->>DB: INSERT ml.eta_predictions (model_version)
  end
  API->>DB: latest predictions per flight
```
