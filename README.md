<div align="center">

# ✈️ Airspace Monitor

**Real-time global airspace tracker with conformal-calibrated ML arrival predictions, H3 traffic anomaly detection, grounded text-to-SQL AI, and carbon-aware Kubernetes operations.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-Strict-3178C6?style=flat-square&logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![TimescaleDB](https://img.shields.io/badge/TimescaleDB-PostgreSQL_16-FDB515?style=flat-square&logo=postgresql&logoColor=black)](https://www.timescale.com/)
[![Kubernetes k3s](https://img.shields.io/badge/k3s-Carbon--Aware-326CE5?style=flat-square&logo=kubernetes&logoColor=white)](https://k3s.io/)
[![LightGBM](https://img.shields.io/badge/ML-LightGBM_%2B_CQR-2E7D32?style=flat-square)](https://lightgbm.readthedocs.io/)
[![Dagster](https://img.shields.io/badge/Orchestration-Dagster-4F43DD?style=flat-square)](https://dagster.io/)

[Highlights](#system-highlights-live-production) • [Product Showcase](#product-showcase) • [Architecture](#architecture) • [Tech Stack](#tech-stack) • [Quickstart](#quickstart-run-locally) • [Documentation](#documentation)

> **Team:** **Alek Hanušić** *(Track B · Product, ML & LLM)* & **Dániel Csorba** *(Track A · Data Platform & Cloud)*  
> MSc Cloud & AI project (8 weeks) — built as an end-to-end production AI & Data Engineering system.

</div>

---

## Product Showcase

### 1. Live Global Airspace Map & Anomaly Overlay
![Live Global Airspace Map](docs/images/01-live-airspace-map.png)   
*10,000+ live aircraft rendered at 60 fps using **MapLibre GL** and **deck.gl**, streamed over **SSE** with client-side dead-reckoning interpolation, H3 resolution-4 traffic anomaly hexagons, and live event alerts.*

### 2. Aircraft Telemetry, Conformal ETA & Destination Inference
![Aircraft Detail Card with ETA and Destination Estimates](docs/images/02-aircraft-detail-eta.png)   
*Clicking any aircraft surfaces its live flight state, **LightGBM + Split-CQR** arrival window (`p10–p90` calibrated interval), **28-day callsign route lookup** (top-3 destination probabilities), and nearby **METAR** airport weather.*

### 3. Grounded "Ask AI" Text-to-SQL & Hourly Briefings
![Ask AI Assistant with SQL Disclosure](docs/images/03-ask-ai-sql-chat.png)   
*Natural-language querying over live airspace data via **`sqlglot` AST-validated** read-only `llm.v_*` views, displaying the exact generated SQL and result table alongside every answer—paired with hourly briefings verified by a deterministic number-check gate.*

---

## System Highlights (Live Production)

| Dimension | Measured Production Result |
|---|---|
| **Live data collection** | 24/7 Raspberry Pi edge collector (`pi-daniel`), 90 s global cadence: **25,300+ snapshots**, **224M+ state vectors**, **3.49M sessionized flights**, **27 GB** compressed TimescaleDB |
| **Live map & SLOs** | 10,000+ aircraft rendered smoothly at 60 fps (MapLibre GL + deck.gl); **99.99%** ingest availability, **99.93%** freshness, **187.7 ms** live-snapshot p95 latency (target ≤ 500 ms) |
| **ETA model (CQR LightGBM)** | **1.655 min** hold-out p50 MAE (**33.5% better** than 25 km historical median B1 at `2.490 min`, **78.1% better** than `d/v` B0 at `7.542 min`); split-CQR `p10–p90` coverage **0.818** (target `0.80 ± 0.05`) |
| **Destination lookup** | Full-population evaluation (238,705 flights / 716,115 rows): **67.0% / 64.3% / 64.2%** Top-1 and **76.7% / 74.7% / 74.7%** Top-3 at 10% / 50% / 90% flight progress vs. 4.8%–34.9% nearest-airport baseline |
| **Unusual-traffic v1** | Leak-free 35-day production hold-out (670/672 buckets): 2,403 persistent flags/day globally, 250 Europe `anomaly_start` events/day, 0.82–1.00 background-adjusted precision on ±30–80% injections |
| **AI briefing & Ask chat** | OpenAI-compatible LLM via Groq free tier (`openai/gpt-oss-20b` for hourly briefings, `openai/gpt-oss-120b` for interactive chat): deterministic number-check gate on every briefing, AST-validated read-only `llm.v_*` text-to-SQL with visible SQL disclosure |
| **Carbon-aware k3s ops** | Simulated grid intensity (`carbon-signal`), Dagster deferral sensor (deferred heavy batch runs to green hours), `carbon-controller` eco-mode HPA cap + SLO guardrail, CodeCarbon gCO₂e tracking |

---

## Architecture

```mermaid
flowchart LR
  subgraph Edge["Edge · Home Raspberry Pi (Docker)"]
    COL["Collector<br/>90 s /states/all + daily /flights/all"]
    SP[("Atomic Spool<br/>+ Parquet Archive")]
    COL --- SP
  end

  OS["OpenSky Network<br/>REST API"] -->|"OAuth2"| COL
  SP -->|"Daily rclone"| R2[("Cloudflare R2<br/>Archives + Backups")]

  subgraph Cloud["Oracle Cloud A1 ARM VM · Single-Node k3s (namespace: airspace)"]
    ING["ingest-api<br/>FastAPI · H3 r4"]
    DB[("PostgreSQL 16<br/>TimescaleDB + PostGIS")]
    STR["stream-worker<br/>Squawks · Go-arounds · ETA"]
    DAG["Dagster<br/>16 Jobs · Carbon Sensor"]
    MLF["MLflow<br/>Private Registry"]
    SIG["carbon-signal<br/>Simulated Grid"]
    CTL["carbon-controller<br/>Eco Mode · SLO Probes"]
    API["public-api<br/>FastAPI · HPA 1–3 · SSE"]
    GRF["Grafana<br/>Ops · Models · Sustainability"]

    ING --> DB
    DB -->|"LISTEN / NOTIFY"| STR
    DB -->|"LISTEN / NOTIFY"| API
    STR --> DB
    STR -.->|"models:/eta@champion"| MLF
    DAG --> DB
    DAG --> MLF
    DAG -->|"intensity & forecast"| SIG
    CTL -->|"intensity"| SIG
    CTL -->|"patch HPA & eco mode"| API
    CTL -->|"SLO probes & energy"| DB
    API --> DB
    GRF --> DB
  end

  COL -->|"HTTPS / Tailscale<br/>gzipped batches"| ING
  DAG -->|"Daily pg_dump"| R2
  WX["aviationweather.gov<br/>+ IEM METAR"] --> DAG
  LLM["OpenAI-Compatible LLM<br/>(Groq free tier)"] <--> API
  LLM <--> DAG

  WEB["Web App<br/>React 19 · MapLibre · deck.gl<br/>(Cloudflare Pages)"] <-->|"REST + SSE"| API
  USER(("Visitor")) --> WEB
```

> **Why the collector runs at home:** OpenSky blocks/throttles data-centre IPs, so the collector runs on a residential Raspberry Pi, spools every response atomically to disk before upload, and pushes gzipped batches to the cloud VM ([ADR-0001](docs/adr/0001-home-collectors-push-to-cloud.md)).

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 19, TypeScript (strict), Vite, MapLibre GL JS, deck.gl (`MapboxOverlay`), TanStack Query, SSE (`EventSource`), Tailwind CSS, Cloudflare Pages |
| **Backend & APIs** | Python 3.12 (`uv`), FastAPI, PostgreSQL 16 + TimescaleDB + PostGIS, `LISTEN/NOTIFY` |
| **ML & Grounded AI** | LightGBM (quantile regression + Split CQR), H3 (`h3-py`), MLflow, `sqlglot`, OpenAI-compatible LLM (`openai/gpt-oss-120b` / `openai/gpt-oss-20b` via Groq) |
| **Data & Cloud Ops** | Dagster, Kubernetes (`k3s`), Docker, Tailscale, Cloudflare R2, Grafana, CodeCarbon, GitHub Actions |

---

## Quickstart (Run Locally)

Any machine with **Docker**, **Node 24 + pnpm**, and **Python 3.12 + uv** can run the full stack against the synthetic fixture database ([D21](docs/11-tasks.md#decided-while-building)):

### 1. Start the backend with synthetic fixture data
```bash
bash infra/dev.sh up
```
This boots TimescaleDB, runs all `db/migrations/`, loads the deterministic synthetic fixture (`db/seeds/fixture`), and starts `ingest-api`, `public-api` (`http://localhost:8001`), `stream-worker`, `dagster` (`http://localhost:3000`), `mlflow` (`http://localhost:5000`), `carbon-signal`, and `grafana` (`http://localhost:3001`).

*(Stop with `bash infra/dev.sh stop`; wipe and re-seed with `bash infra/dev.sh wipe`.)*

### 2. Start the frontend
```bash
cd web
pnpm install
VITE_API_BASE=http://localhost:8001/api/v1 pnpm dev
```
Open `http://localhost:5173`. Without `VITE_CARTO_KEY`, the map automatically falls back to OpenFreeMap Dark.

### 3. Run linters and tests
```bash
# Python (uv workspace)
uv sync --all-packages --dev
uv run ruff check .
uv run ruff format --check .
uv run mypy libs
uv run pytest

# Web
cd web
pnpm lint && pnpm typecheck && pnpm test:run && pnpm build
```

---

## Demo & Reports

- **Final Course Report (M6.3):** [docs/reports/final-report.md](docs/reports/final-report.md)
- **Demo Video Storyboard & Script (M6.1):** [docs/reports/demo-script.md](docs/reports/demo-script.md) *(record and link the final video URL here)*
- **Model Cards (M6.2):**
  - [ETA Arrival-Time Model Card](ml/eta/MODEL_CARD.md)
  - [Unusual-Traffic Anomaly Model Card](ml/anomaly/MODEL_CARD.md)
  - [Destination Route-Lookup Model Card](ml/destination/MODEL_CARD.md)
- **Earlier Week-1 Summary PDFs:** [Project Summary PDF](docs/reports/Airspace-Monitor-Project-Summary.pdf) · [How It Works PDF](docs/reports/Airspace-Monitor-How-It-Works.pdf)

---

## Known Limits

| Limit | What we do |
|---|---|
| OpenSky only sees what volunteers' ADS-B receivers hear, so a receiver outage looks like a traffic drop | "Low" anomaly cells and events carry a receiver coverage-gap caveat |
| Aircraft do not broadcast destinations | Destinations are shown as top-3 28-day callsign history shares, labelled as estimates |
| 90 s global snapshot interval | Arrival times are shown as conformal-calibrated `p10–p90` ranges; live ETA serves inside 150 km with an approach altitude floor |
| No airline schedules or ATC clearances | Far-out ETAs have wider ranges and cannot foresee holding or runway swaps |
| Home internet dependency for edge collection | Local disk spool + Parquet archive survives outages; gaps appear in the event feed and ops dashboard |
| Text-to-SQL is probabilistic | Strictly read-only curated views (`llm.v_*`), AST allow-list (`sqlglot`), every answer displays its SQL and result table |

---

## Documentation

The documents in `docs/` are the system's source of truth:

| Doc | What it covers |
|---|---|
| [00 Overview](docs/00-overview.md) | Scope (core vs stretch), success criteria, data limits, glossary |
| [01 Architecture](docs/01-architecture.md) | Components, k3s hosting, deployment, security, sizing, cost |
| [02 Data sources](docs/02-data-sources.md) | OpenSky, METAR, OurAirports, OpenFlights, Natural Earth |
| [03 Data model](docs/03-data-model.md) | Databases, schemas, hypertables, retention, least-privilege roles |
| [04 Pipelines](docs/04-pipelines.md) | Collector, ingest, stream worker, Dagster jobs, catch-up, DQ checks |
| [05 API contract](docs/05-api-contract.md) | Every HTTP endpoint, SSE stream, and payload schema |
| [06 ML](docs/06-ml.md) | Unusual traffic, CQR ETA, destination inference, MLflow conventions |
| [07 LLM](docs/07-llm.md) | Airspace briefing, guarded text-to-SQL chat, evaluation |
| [08 Frontend](docs/08-frontend.md) | Layout, deck.gl layers, smooth motion, visual tokens |
| [09 Conventions](docs/09-conventions.md) | Repo layout, tooling, CI/CD, forward-only migrations, secrets |
| [10 Roadmap](docs/10-roadmap.md) | Milestones, stretch order, work split, key decisions |
| [11 Tasks](docs/11-tasks.md) | Detailed status tracker and decisions made while building (`D1`–`D21`) |
| [12 Security checklist](docs/12-security-checklist.md) | Pre-launch security verification items |
| [13 UML](docs/13-uml.md) | Class diagrams (carbon-aware operations, flights and ETA) and sequence diagrams (eco mode, deferral, model exchange) |
| [14 Observability](docs/14-observability.md) | Metrics, logs, traces, alerts and SLOs (post-submission phase 1, in progress) |
| [Runbooks](docs/runbooks/) | One page per alert: what it means, how to confirm and fix it |
| [ADRs](docs/adr/) | Architecture Decision Records (`0001`–`0012`; `0008`–`0012` proposed), each with trade-offs and a sustainability section |

---

## Data and Credits

- Flight data: [The OpenSky Network](https://opensky-network.org) — **non-commercial use only**; attribution stays visible in the UI footer.
- Aircraft registrations and types: [OpenSky aircraft database](https://opensky-network.org) (non-commercial use).
- Airports and runways: [OurAirports](https://ourairports.com) (public domain).
- Airlines: [OpenFlights](https://openflights.org/data) (ODbL 1.0).
- Country borders: [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Weather: [aviationweather.gov](https://aviationweather.gov) and the Iowa Environmental Mesonet.
- Basemap: © CARTO / OpenFreeMap © OpenStreetMap contributors.
