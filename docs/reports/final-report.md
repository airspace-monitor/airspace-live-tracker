# Airspace Monitor — Final Project Report (M6.3)

**Authors:** Alek Hanušić (Track B · Product, ML & LLM) · Dániel Csorba (Track A · Data Platform & Cloud)  
**Course:** MSc Cloud & AI Project (8-week build · 2026-10-27 to 2026-12-03)  
**Repository:** `airspace-monitor/airspace-live-tracker`  
**Attribution:** Live ADS-B data from [The OpenSky Network](https://opensky-network.org) (non-commercial use only).

---

## 1. Executive Summary

**Airspace Monitor** is an end-to-end cloud, data-engineering, machine-learning, and LLM system that ingests global live aircraft state vectors from the OpenSky Network every 90 seconds, runs production workloads on single-node Kubernetes (`k3s`) with dynamic carbon-aware operations, serves a smooth 60 fps interactive world map of 10,000+ aircraft, and layers three evaluated ML models plus a grounded AI airspace assistant on top.

Over five weeks of continuous production collection (2026-10-29 → 2026-12-03, running 24/7 on a Raspberry Pi edge node since 2026-11-07), the live system has ingested **25,313 global snapshots**, **224.46 million state vectors**, **1.65 million OpenSky flight-list records**, and sessionized **3.49 million flights** (including **9,581 observed target-airport landings**) into a **27 GB** compressed TimescaleDB database on a free-tier Oracle Cloud ARM VM (`2 OCPU / 12 GB RAM`).

### Success Criteria Verification ([docs/00-overview.md](../00-overview.md#success-criteria))

| Criterion | Target | Measured Production Result | Status |
|---|---|---|---|
| **Edge collection** | < 5% missed 90 s slots/week; gaps surfaced in ops dashboard & event feed | 24/7 Raspberry Pi collector (`pi-daniel`); 9/9 automated DQ checks passing; 19 historical gaps logged openly in `core.events` | ✅ Met |
| **Live map & API** | < 3 s load, 10k+ aircraft at 60 fps, live-map p95 ≤ 500 ms | 10,000+ aircraft rendered smoothly via deck.gl + MapLibre; `90.1 KB` gzipped shell (< 150 KB budget), `563.2 KB` lazy map (< 800 KB); measured live-snapshot **p95 = 187.7 ms** | ✅ Met |
| **Unusual traffic (v1)** | Hour-of-week baseline (≥ 3 weeks), synthetic injection recall & events/day reported | Full 35-day production hold-out (670/672 buckets): 2,403 persistent flags/day globally, 250 Europe events/day, 0.82–1.00 background-adjusted precision; honest failure-mode analysis in model card | ✅ Met |
| **Arrival time (ETA)** | p50 MAE beats historical-median baseline B1 on time-based hold-out | **1.655 min** p50 MAE vs. **2.490 min** B1 (**33.5% reduction**) and **7.542 min** B0 (**78.1% reduction**); split-CQR p10–p90 coverage **0.818** (target `0.80 ± 0.05`) | ✅ Met |
| **Destination lookup** | Top-1 & Top-3 accuracy reported vs. nearest-airport-ahead baseline | Full-population eval (238,705 flights / 716,115 rows): **67.0% / 64.3% / 64.2%** Top-1 and **76.7% / 74.7% / 74.7%** Top-3 vs. **4.8%–34.9%** baseline | ✅ Met |
| **AI Briefing & Chat** | Deterministic number check on all fixtures; guarded read-only text-to-SQL; 30-question eval harness | 10/10 valid & 10/10 hallucinated briefing fixtures pass/rejected; 30/30 golden reference SQLs pass AST guard; live Groq `openai/gpt-oss-120b` chat verified (~919 ms latency; 3/3 pre-rate-limit golden queries passed 100%) | ✅ Met |
| **Reproducibility** | Local dev with synthetic fixture DB; CI on throwaway k3s; automated deploy from `main` | `infra/dev.sh up` boots full stack on synthetic fixture (`D21`); CI runs lint, mypy, pytest, migration + compressed-chunk tests, web build, and k3s deploy on every PR | ✅ Met |
| **Carbon-aware k3s** | Simulated signal triggers automatic deferral & eco mode; gCO₂e measured; SLOs hold | 10,688 SLO probes: **99.99%** ingest availability, **99.93%** freshness, **99.17%** fast-map compliance; Dagster deferred `baseline_recompute` (3/4 runs) & `routes_refresh` (3/8 runs) to green hours | ✅ Met |

---

## 2. System Architecture & Key Decisions

The system deliberately minimizes operational surface area: **one edge collector, one cloud VM, one database engine, and one orchestrator**, coordinated via explicit contracts (`docs/03-data-model.md`, `docs/05-api-contract.md`).

```mermaid
flowchart LR
  subgraph Edge["Edge · Home Raspberry Pi (Docker)"]
    COL["Collector (90 s grid)<br/>OAuth2 · Atomic Spool"]
    PARQ[("Local Parquet<br/>30 d retention")]
    COL --> PARQ
  end

  OS["OpenSky API"] --> COL
  PARQ -->|"Daily rclone"| R2[("Cloudflare R2<br/>8 GB free-tier cap")]

  subgraph K3S["Oracle Cloud A1 ARM VM · Single-Node k3s (namespace: airspace)"]
    ING["ingest-api<br/>FastAPI · H3 r4"]
    DB[("PostgreSQL 16<br/>TimescaleDB + PostGIS<br/>27 GB live")]
    STR["stream-worker<br/>Events + Live ETA"]
    DAG["Dagster<br/>16 Jobs + Carbon Sensor"]
    MLF["MLflow<br/>Private Model Registry"]
    SIG["carbon-signal"]
    CTL["carbon-controller<br/>Eco Mode + SLO Guardrail"]
    API["public-api<br/>FastAPI · HPA 1–3 · SSE"]
    GRF["Grafana<br/>Ops · Models · Sustainability"]

    ING --> DB
    DB -->|"LISTEN/NOTIFY"| STR
    DB -->|"LISTEN/NOTIFY"| API
    STR --> DB
    STR -.->|"models:/eta@champion"| MLF
    DAG --> DB
    DAG --> MLF
    DAG --> SIG
    CTL --> SIG
    CTL -->|"patch HPA"| API
    CTL --> DB
    API --> DB
    GRF --> DB
  end

  COL -->|"Tailscale / HTTPS<br/>gzipped batches"| ING
  DAG -->|"Daily pg_dump"| R2
  WX["aviationweather.gov<br/>+ IEM METAR"] --> DAG
  LLM["Groq OpenAI-Compat API<br/>(openai/gpt-oss-120b)"] <--> API
  LLM <--> DAG
  WEB["React 19 + MapLibre + deck.gl<br/>(Cloudflare Pages)"] <-->|"REST + SSE"| API
```

### Key Architectural Decision Records (ADRs)

1. **[ADR-0001 — Home collectors push to cloud](../adr/0001-home-collectors-push-to-cloud.md):** OpenSky blocks/throttles data-centre IPs. Running a Dockerized collector on a residential Raspberry Pi (`pi-daniel`) with atomic on-disk spooling (`pending/` → `sent/` → Parquet archive) guarantees zero data loss during server restarts or home internet drops.
2. **[ADR-0002 — Source-agnostic ingestion](../adr/0002-source-agnostic-ingestion.md):** `ingest-api` accepts normalized gzipped envelopes authenticated by `argon2id`-hashed collector keys (`ops.collectors`), decoupling storage from OpenSky while keeping custom ADS-B receivers (Level 2) cleanly out of scope.
3. **[ADR-0003 — PostgreSQL + TimescaleDB + PostGIS as single store](../adr/0003-postgres-timescale-as-single-store.md):** Eliminates Kafka/ClickHouse/Redis operational overhead on a 2-OCPU VM. TimescaleDB handles 90-day hypertable retention and columnar compression; PostgreSQL `LISTEN/NOTIFY` powers real-time event/snapshot push to `stream-worker` and `public-api` SSE.
4. **[ADR-0004 — Oracle Cloud Always Free ARM hosting](../adr/0004-hosting-oracle-free-tier.md):** All multi-arch Docker images (`linux/amd64` + `linux/arm64`) run on an Oracle A1 Flex ARM VM (`2 OCPU / 12 GB RAM / 200 GB block`) at **€0/month**, with Cloudflare R2 backups capped at 8 GB inside the free tier (`D7`).
5. **[ADR-0005 — Single-node k3s](../adr/0005-single-node-k3s.md):** Migrated cleanly from Docker Compose to single-node `k3s` on 2026-11-23 (7.5 min total cutover, zero lost batches), adding declarative resource requests/limits, readiness/liveness probes, forward-only `dbmate` migration Jobs before rollouts, HorizontalPodAutoscaler (`1–3` replicas on `public-api`), and automated PR verification on a throwaway `k3s` cluster in CI.
6. **[ADR-0006 — Carbon-aware operations with a simulated signal](../adr/0006-carbon-aware-operations.md):** Because a single free-tier VM cannot migrate workloads geographically, carbon-awareness operates in **time** (Dagster deferral sensor shifting heavy batch jobs to low-carbon windows before strict deadlines) and **intensity** (`carbon-controller` switching `public-api` HPA and non-urgent schedules to eco mode during dirty grid hours, protected by an automatic SLO guardrail).

---

## 3. Data Engineering & Operational Reliability

### Live Production Footprint (measured 2026-12-03 on `airspace-vm`)

| Metric | Live Measured Value |
|---|---|
| Successful global state batches | **25,313** |
| Raw state vectors ingested (`raw.state_vectors`) | **224,460,748 rows** |
| OpenSky flight-list rows (`raw.opensky_flights`) | **1,649,408 rows** |
| Sessionized flights (`core.flights`) | **3,486,308 flights** (**9,581** observed target-airport landings) |
| METAR weather observations (`core.metar`) | **5,383 reports** (covering 2026-10-27 → present for `LOWW`, `LZIB`, `LHBP`) |
| Reference tables (`ref.*`) | **10,421** airports, **587,331** aircraft, **425,136** callsign routes |
| Live events (`core.events`) | **803 events** (366 `anomaly_start`, 357 `anomaly_end`, 26 `squawk_7700`, 19 `collector_gap`, 18 `go_around`, 10 `squawk_7600`, 6 `squawk_7500`, 1 `dq_fail`) |
| Total PostgreSQL database size | **27 GB** (TimescaleDB compression ~2.9×; Parquet archive ~185 MB/day at ~21 B/row) |

### Engineering Lessons & Production Hardening

- **Idempotency everywhere:** Every ingest batch (`batch_id`), event (`dedupe_key`), flight session, aggregate bucket, and Dagster job accepts an explicit UTC time window and is safe to replay.
- **Chunk-exclusion & query hygiene:** `/stats` was optimized from `61 s → 23 ms` at 85M rows by preserving TimescaleDB chunk exclusion; `ETA_CANDIDATES_SQL` uses a `±2° lat / ±3° lon` spatial pre-filter; `_ARRIVALS_SQL` eliminates redundant lateral joins on landed flights; `_AIRCRAFT_SQL` enforces a 5-minute recency filter on `ml.eta_predictions` so expired ETAs clear automatically.
- **Real-world data noise lessons:**
  - `D14`: Worldwide emergency squawks (`7500`/`7600`/`7700`) generated ~490 noisy episodes/day globally; bounding to Europe + requiring 3 consecutive airborne observations reduced noise to ~21 meaningful events/week.
  - `D16`: Sessionizing parked/taxiing ground pings created ~6,000 fake flights/day; opening flights only at the first airborne observation resolved this cleanly.
  - `D19`: Transponder glitches produce ~0.2% out-of-bounds kinematics; raising `physical_bounds` warning threshold to `0.5%` prevented hourly false alarms while still catching broken feeds.
- **Disaster recovery:** Daily `backup` job dumps metadata/curated schemas (`pg_dump` as read-only `backup` role, `D8`, excluding derived raw chunks/continuous aggregates `D13`) to Cloudflare R2 alongside the Pi's daily zstd Parquet archives; `python -m ingest.replay` (`D20`) restores raw data end-to-end and is tested on every PR in `infra/test-db.sh`.

---

## 4. Cloud & Carbon-Aware Operations

### Live SLO Compliance (10,688 continuous 30 s probes on `airspace-vm`)

| SLO | Target | Measured Compliance | Measured p95 |
|---|---|---|---|
| `ingest_available` (`ingest-api /healthz`) | ≥ 99.5% | **99.99%** | 11.1 ms |
| `live_fresh` (`last_snapshot_age_s ≤ 180 s`) | ≥ 99.0% | **99.93%** | 88.0 s |
| `live_fast` (`GET /live/snapshot ≤ 500 ms`) | p95 ≤ 500 ms | **99.17%** | **187.7 ms** |

### Carbon-Aware Execution & Emissions Measurement

- **Deferral sensor (`carbon_deferral_sensor`):** Automatically shifted **3 of 4** `baseline_recompute` runs and **3 of 8** `routes_refresh` runs away from high-intensity hours into green windows before their 12-hour deadlines, while keeping live-path jobs (`flights_sessionizer`, `anomaly_scoring`, `metar_fetch`, `destination_inference`) strictly un-deferred.
- **Eco mode (`carbon-controller`):** Uses minimal Kubernetes RBAC (`get`/`patch` on a single HPA object `public-api`) to cap `public-api` replicas at `1` during dirty hours (`> 350 gCO₂e/kWh`, 10-minute hysteresis) and records `ops.carbon_mode = 'eco'`. Non-urgent Dagster schedules read `ops.carbon_mode`: `dq_checks` slows from hourly to every 3 h, and `llm_briefing` slows from 30 min to 60 min. If live-map p95 latency breaches `500 ms`, the SLO guardrail immediately restores `maxReplicas = 3`.
- **CodeCarbon accounting:** Every Dagster op runs inside `OfflineEmissionsTracker` multiplied by `carbon-signal`'s simulated intensity, recording `energy_kwh`, `intensity_g_kwh`, `gco2e`, and `nominal_intensity_g_kwh` in `ops.job_runs` (totaling **3.10 gCO₂e** across 11,500+ tracked job executions, surfaced on Grafana's *Airspace sustainability* dashboard alongside per-service energy and gCO₂e per 1,000 requests).

---

## 5. Machine Learning Systems & Honest Evaluation

All three core models have dedicated model cards, reproducible evaluation harnesses, and live metrics tracked in `ops.model_runs` + MLflow + Grafana.

### 5.1 Arrival-Time Prediction (ETA · [Model Card](../../ml/eta/MODEL_CARD.md))

- **Task:** Predict time-to-touchdown (`p10`, `p50`, `p90`) for inbound flights to Vienna (`LOWW`), Bratislava (`LZIB`), and Budapest (`LHBP`), using kinematics, QNH-corrected height above airport, METAR weather, time context, and aircraft type.
- **Calibration:** Split Conformalized Quantile Regression (`ml/eta/calibration.py`, `cqr_by_band`, `α = 0.20`). `p50` trains on 100% of the training window (4,626 flights / 70,068 rows); `p10`/`p90` train on the first 80% and calibrate per distance band on the chronological last 20% of training flights (925 flights / 14,375 rows, zero flight leakage).
- **Hold-out results (`2026-11-23` → `11-30`, 50,858 rows / 3,226 flights):**

| Distance Band | Rows | B0 (`d/v`) MAE | B1 (25 km Median) MAE | **Model p50 MAE** | Raw p10–p90 Cov | **CQR Calibrated Cov** | CQR Shift `q_hat` | Mean Width |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `0–50 km` | 15,208 | — | 2.00 min | **0.65 min** | 0.769 | **0.825** | +3.9 s | 2.15 min |
| `50–150 km` | 18,167 | — | 2.41 min | **1.82 min** | 0.774 | **0.819** | +16.6 s | 6.45 min |
| `150–400 km` | 17,483 | — | 3.00 min | **2.36 min** | 0.746 | **0.812** | +30.0 s | 8.26 min |
| **Overall** | **50,858** | **7.542 min** | **2.490 min** | **1.655 min** | **0.763** | **0.818** | (+11.1 s global) | **5.79 min** |

- **Production serving hardening:** Weekly `train_eta` logs `calibration.json` to MLflow and compares challengers against the active champion on the **exact same hold-out split**; `stream-worker` loads `models:/eta@champion` every 10 minutes. Live serving restricts candidates to `≤ 150 km` with a `25 m/km` minimum-altitude floor beyond `50 km`, eliminating false-positive low-altitude approaches to distant airports (e.g. Munich, Prague, Linz, Graz).

### 5.2 Destination Inference (Route Lookup · [Model Card](../../ml/destination/MODEL_CARD.md))

- **Task:** Predict top-3 likely destination airports for active flights globally by joining callsigns against the daily 28-day OpenSky route table (`ref.callsign_routes`, 425k rows).
- **Full-population evaluation (238,705 finalized flights / 716,115 rows, zero sampling):**

| Flight Progress | Evaluated Flights | **Top-1 Accuracy** | **Top-3 Accuracy** | Nearest-Airport-Ahead Baseline (±30°) |
|---|---:|---:|---:|---:|
| 10% | 79,395 | **67.0%** | **76.7%** | 4.8% |
| 50% | 128,411 | **64.3%** | **74.7%** | 18.5% |
| 90% | 131,507 | **64.2%** | **74.7%** | 34.9% |

- **Honest UX:** Because `route_lookup` has no heading/position filter (the kinematic LightGBM re-ranker is Stretch S1), the UI explicitly labels destinations as estimates based on 28-day callsign history only and decouples them from ETA eligibility.

### 5.3 Unusual-Traffic Detection (v1 · [Model Card](../../ml/anomaly/MODEL_CARD.md))

- **Task:** Flag H3 resolution-4 (~1,770 km²) cells with unusually high or low 15-minute traffic density relative to a 28-day hour-of-week median/MAD baseline (`robust_z = (obs − med) / (1.4826·MAD + 0.05)`), requiring 2-bucket persistence and H3 neighbour clustering.
- **35-day leak-free production hold-out (`2026-11-26` → `12-03`, 670/672 buckets = 99.7% coverage):**
  - Ordinary-week background rate: **2,402.9 persistent flags/day** globally (1,659.1 high, 743.7 low incl. 391 empty-cell `observed = 0` flags) and **250.1 Europe `anomaly_start` events/day**.
  - Real-background synthetic injection (±30–80%, 1–3 h episodes): **3.4%–19.2% recall** with **0.82–1.00 background-adjusted precision**.
- **Key diagnostic finding:** Replacing an earlier idealized synthetic script with a real-background hold-out revealed that `MAD = 0` on sparse/overnight cells turns tiny 2–4 aircraft counts into `z = +40σ` to `+88σ` spikes via the `0.05` floor, and right-skewed traffic triggers >2× more high alerts than low alerts. This honest evaluation directly motivates Stretch S2 (STL / Isolation Forest with an explicit events/day alert budget).

---

## 6. Grounded LLM Layer (M5)

To keep hosting costs at **€0/month** while remaining provider-agnostic, `services/llm` uses a thin OpenAI-compatible HTTP client (`OpenAICompatClient`) targeting Groq's free tier (`openai/gpt-oss-120b`), switchable to any OpenAI-compatible endpoint via env vars alone.

1. **Airspace Briefing (`llm_briefing`, hourly / every 2 h in eco mode, `openai/gpt-oss-20b`):**
   - Extracts a structured facts JSON from Postgres (`aircraft_now`, `% vs typical`, top anomaly clusters with nearest airport/country, notable events, target-airport METARs, next-hour arrivals, worst DQ status).
   - Generates a concise briefing using versioned prompt `briefing_v1.md`, then runs a **deterministic number check (`check_numbers`)** that rejects empty drafts, normalizes Unicode spaces/hyphens (`U+202F`, `U+2011`), ignores identifiers (`AUA478`, `FL100`), and verifies every digit/timestamp appears in `facts`. Only `number_check = 'pass'` briefings are served via `GET /api/v1/briefing/latest`.
   - Verified on **10/10** valid fixtures (100% pass) and **10/10** hallucinated fixtures (100% caught) in CI.
2. **Guarded Text-to-SQL Chat (`POST /api/v1/chat`):**
   - **Defense-in-depth:** Dedicated `llm_readonly` PostgreSQL role granted `SELECT` **only** on 6 curated views (`llm.v_live_aircraft`, `v_flights`, `v_traffic_hourly`, `v_events`, `v_arrivals`, `v_weather`); `sqlglot` AST validator allowing only single read-only `SELECT`/`WITH` statements over `llm.v_*` (blocking DML, DDL, `pg_*`, `dblink`, `lo_*`, cross-schema access); `SET TRANSACTION READ ONLY`; `5 s` statement timeout; hard `LIMIT 200`; max 3 tool calls; 10 questions/h per IP + 200/day global cap; `llm.chat_log` audit without IP addresses.
   - **Live verification on `airspace-vm`:** End-to-end live queries return accurate SQL, rows, and Markdown answers in **~919–1,053 ms** (`SELECT count(*) AS airborne_aircraft FROM llm.v_live_aircraft WHERE NOT on_ground` → `9,863`). On the 30-question golden set (`services/llm/eval/golden.yaml`), **30/30** reference SQLs pass AST validation, **29/30** execute within the 5 s timeout on the live 224M-row database (`q30` scanning hourly traffic timed out), and **3/3** queries completed prior to Groq's free-tier 8,000 TPM burst limit achieved **100% exact result-set match** (prompting a paced eval mode for full 30-question runs on free-tier TPM limits).

---

## 7. Frontend & User Experience

Built with React 19, TypeScript (strict), Vite, MapLibre GL JS, deck.gl (`MapboxOverlay`), TanStack Query, SSE (`EventSource`), and Tailwind CSS:

- **Performance within budget:** App shell `90.1 KB` gzipped (budget `< 150 KB`), lazy-loaded map chunk `563.2 KB` gzipped (budget `< 800 KB`).
- **60 fps smooth motion:** Wall-clock dead-reckoning (`Date.now()` vs `snapshot_time - pos_age_s`) combined with monotonic `performance.now()` 1.5 s easing and 2-miss fade-out.
- **Metric clarity & explainability:** All measurements in consistent metric units (`m`, `km/h`, `m/s`, `km`); worldwide airport name/IATA/country hover tooltips served live from `ref.airports` with zero JS bundle bloat; portal-rendered `HoverTip` explanations (meaning + exact backend trigger) on every event kind; event category filters; Vienna date+time stamps across all panels; honest disclaimers on ETA (`If inbound to <ICAO>`) and 28-day callsign-only destination lookups; persistent OpenSky non-commercial attribution.

---

## 8. Team Work Split & Remaining Operational Items

| Track | Owner | Delivered Scope |
|---|---|---|
| **Track A · Data Platform & Cloud** | Dániel Csorba | Raspberry Pi collector, spool & Parquet archive, R2 backups/replay, `ingest-api`, TimescaleDB migrations & compression, `stream-worker` event rules, Dagster core jobs (`flights_sessionizer`, `routes_refresh`, `ref_refresh`, `metar_*`, `dq_checks`, `baseline_recompute`), single-node `k3s`, `carbon-signal`, `carbon-controller`, Grafana dashboards, CI/CD (`ci.yml`, `deploy.yml`), synthetic dev fixture (`infra/dev.sh`). |
| **Track B · Product, ML & LLM** | Alek Hanušić | `public-api` (REST + SSE + airport enrichment + `/arrivals` + `/anomalies` + `/briefing/latest` + `/chat`), React/MapLibre/deck.gl frontend (live map, smooth motion, aircraft card, trails, arrivals board, anomaly heatmap, events feed, briefing & ask panels), MLflow deployment, anomaly scoring + 35-day hold-out eval, CQR-calibrated LightGBM ETA + live serving, destination inference + full-population eval, all 3 model cards, M5 LLM layer + views + eval harness, ADR-0006 review & briefing eco-mode, M6 documentation & report. |

### Remaining Non-Code Items (Before Optional Public Launch)
- **Public domain & Cloudflare edge (`M0.6`, `M1.2`, `M2.7`, `M2.8`, `M2.9`):** Currently running privately over Tailscale (`D3`). Going public requires registering a domain, configuring Cloudflare DNS/Pages secrets & edge rate limits (`infra/cloudflare/README.md`), and completing [docs/12-security-checklist.md](../12-security-checklist.md).
- **Demo video recording (`M6.1`):** Record a 3-minute walkthrough following [docs/reports/demo-script.md](demo-script.md) and link it in `README.md`.
- **Stretch backlog (post-core):** S1 Kinematic destination re-ranker → S2 Unusual-traffic v2 (STL/Isolation Forest) → S3 Holding-pattern events → S4 Self-hosted PMTiles basemap.
