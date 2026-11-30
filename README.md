# Airspace Monitor

> Working title. Team: Alek Hanušić & Dániel Csorba. MSc Cloud & AI project, built as a portfolio
> piece for AI and Data Engineering roles.

Airspace Monitor is a live, OpenSky-backed view of the airspace above Europe. It collects every
aircraft position it can see every 90 seconds, turns those positions into flights, shows the live
map and an event feed, estimates where flights are going, and — once the remaining ML and LLM
milestones land — predicts arrival times and answers questions about the airspace.

The project is deliberately built as a small production system, not a notebook: a home collector,
an ingest API, TimescaleDB/PostGIS, scheduled Dagster jobs, a public read API, a React map, a
simulated carbon signal and a security/deployment story.

**Current status:** the live map, aircraft card, smooth motion, trail, events paging/fly-to and
route-based destination estimates are working. ETA data/baselines and destination evaluation are
in progress; the ETA model, anomaly heatmap and LLM panels are not served yet. The public Pages URL
is still gated by the external Cloudflare/security work.

---

## Contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
  - [System context](#system-context)
  - [Components](#components)
  - [Live path](#live-path)
  - [Batch and ML path](#batch-and-ml-path)
  - [Deployment topology](#deployment-topology)
- [Data and storage](#data-and-storage)
- [Reliability and failure behaviour](#reliability-and-failure-behaviour)
- [Security](#security)
- [Observability](#observability)
- [Quickstart](#quickstart)
- [Demo](#demo)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Current milestones](#current-milestones)
- [Credits](#credits)

---

## What it does

| Capability | What it gives you | Status |
|---|---|---|
| Live map | Aircraft positions, altitude colours, smooth motion, hover, selected trail | Working |
| Aircraft card | Callsign, type/registration/airline, altitude/speed/vertical rate, trail, destination estimates | Working; ETA placeholder |
| Events | Squawk, go-around, collector-gap and DQ events, cursor paging, map fly-to | Working |
| Destination estimate | Top-3 arrival airports from a callsign's 28-day route history | Live via `destination_inference` |
| ETA | Arrival-time range for LOWW/LZIB/LHBP | Data/baselines in progress; model not served |
| Anomaly heatmap | More/less traffic than normal for the hour of week | Planned |
| AI briefing / chat | Fact-grounded summary and text-to-SQL questions | Planned |
| Ops dashboard | Collection health, gaps, job runs, model runs, carbon | Grafana, tailnet only |
| Carbon-aware ops | Simulated grid signal, deferred jobs, eco profile | Signal + readings live; controller planned |

The project intentionally does **not** claim safety-of-flight accuracy. Aircraft do not broadcast
their destination, the collector sees each aircraft only every 90 seconds, and weather/ATC data are
limited. The UI labels estimates as estimates and shows ranges where a range exists.

---

## Architecture

### System context

```mermaid
flowchart LR
    OS["OpenSky Network<br/>states + flight lists"]
    METAR["aviationweather.gov<br/>METAR"]
    REF["OurAirports / OpenSky aircraft DB<br/>OpenFlights / Natural Earth"]

    subgraph Edge [Home edge]
        COL["Raspberry Pi collector<br/>90 s polling, local spool"]
    end

    subgraph VM [Oracle A1 VM · Tailscale · single-node k3s]
        ING["ingest-api<br/>:8000"]
        DB[(TimescaleDB + PostGIS<br/>raw · ref · core · agg · ml · llm · ops)]
        STR["stream-worker<br/>events from snapshots"]
        API["public-api<br/>:8001"]
        DAG["Dagster<br/>webserver · daemon · code"]
        CARBON["carbon-signal<br/>:8002"]
        GRAF["Grafana<br/>:3001"]
    end

    subgraph Browser [Browser]
        WEB["React + Vite<br/>MapLibre + deck.gl"]
    end

    OS -->|OAuth2 + HTTPS| COL
    METAR -->|HTTP| DAG
    REF -->|download| DAG
    COL -->|idempotent batches<br/>over Tailscale| ING
    ING -->|raw writes| DB
    DB -->|LISTEN/NOTIFY| STR
    STR -->|core.events| DB
    DAG -->|scheduled SQL jobs| DB
    CARBON -->|intensity| DAG
    DB -->|reads| API
    API -->|REST + SSE| WEB
    GRAF -->|SQL| DB
```

The browser never touches the database. `public-api` is the only read surface; `ingest-api` is the
only collector write surface. Both are private services on the VM's tailnet.

### Components

| Component | Runtime | Responsibility | Interfaces / storage |
|---|---|---|---|
| **collector** | Raspberry Pi, Docker | Poll OpenSky every 90 s, keep a local spool, upload idempotent batches, fetch daily flight lists, compact archives | OpenSky OAuth2; `collector/spool`; `POST /ingest/v1/batches` |
| **ingest-api** | FastAPI on k3s | Validate and persist state-vector and flight-list batches as `ingest_writer` | `POST /ingest/v1/batches`; `raw.*` |
| **TimescaleDB + PostGIS** | `timescaledb-ha` on k3s | System of record: raw positions, reference data, curated flights/events, aggregates, ML/LLM tables | PostgreSQL 16, TimescaleDB, PostGIS; internal `db:5432` |
| **stream-worker** | Python on k3s | React to new snapshots: squawk and go-around events, initial destination/ETA inference later | `LISTEN new_snapshot`; `core.events`, `ml.*` |
| **public-api** | FastAPI on k3s | Read-only API for the web app: snapshot, stats, aircraft, track, events, SSE, health | `:8001` on the tailnet; `app_reader`; CORS + 60/10 s limiter |
| **Dagster orchestrator** | Dagster + `dagster-code` | Scheduled jobs: sessionizer, labels, routes, METAR, destination inference, aggregates, backups, benchmarks, DQ | Webserver `:3000` on the tailnet; jobs write `ops.job_runs` |
| **carbon-signal** | Python on k3s | Deterministic simulated grid intensity + forecast + demo override | `:8002` cluster-internal |
| **Grafana** | Grafana on k3s | Ops and sustainability dashboards; public models dashboard later | `:3001` tailnet only |
| **web** | React 19 + Vite; Cloudflare Pages target | Live map, events, aircraft card, panels, mobile bottom sheet | `/api/v1` through Vite proxy in dev; Pages + `VITE_API_BASE` in production |

### Live path

1. The collector polls `/states/all` on the 90-second grid. It **writes the response to the local
   spool before attempting upload**, so a network outage does not lose a snapshot.
2. The uploader sends the oldest batches first to `ingest-api`. Batch IDs are UUIDv7 idempotency
   keys; a replay is a no-op.
3. `ingest-api` writes `raw.state_vectors` and `raw.opensky_flights` and records the batch in
   `ops.ingest_batches`.
4. A PostgreSQL trigger sends `NOTIFY new_snapshot`. `stream-worker` reacts to the newest snapshot,
   writes events, and `public-api` forwards live event notifications over SSE.
5. The web app loads `/stats` and `/live/snapshot`, then opens `/live/stream`. On `snapshot_ready`
   it refetches the snapshot; on `event` it updates the feed and can fly the map to the event.
6. The map renders the latest state vectors with MapLibre + deck.gl, dead-reckons between snapshots,
   draws the selected trail, and shows the aircraft card.

### Batch and ML path

```mermaid
flowchart LR
    SV["raw.state_vectors"] --> SES["flights_sessionizer<br/>every 5 min"]
    SES --> FL["core.flights<br/>active · completed · lost"]
    FL --> LAB["flight_labels_merge<br/>daily 08:00"]
    LAB --> FL
    OL["raw.opensky_flights"] --> RTE["routes_refresh<br/>daily 08:30"]
    RTE --> CR["ref.callsign_routes"]
    FL --> DI["destination_inference<br/>every 5 min"]
    CR --> DI
    DI --> DP[("ml.dest_predictions")]
    FL --> ETA["ETA features + baselines<br/>M4.6/M4.7"]
    SV --> ETA
    METAR["core.metar"] --> ETA
    ETA --> MODEL[("ETA model + model card")]
    AGG["agg.traffic_h3_15m"] --> AN["anomaly_scoring<br/>planned"]
    AN --> EV[("ml.anomalies + core.events")]
```

- **Flights:** the sessionizer groups contiguous airborne points into one flight. It uses the 20-min
  gap, takeoff, callsign change and airport-proximity rules; one active flight per aircraft.
- **Routes:** `routes_refresh` rebuilds `ref.callsign_routes` from 28 days of OpenSky flight lists.
  `destination_inference` writes the top three destinations per active flight into
  `ml.dest_predictions`; the aircraft card reads the latest row through `/aircraft/{icao24}`.
- **ETA:** the training data uses observed arrivals, an explicit inbound-candidate rule, and a
  time-based hold-out. B0 is distance/speed; B1 is the historical median by airport and 25 km band.
  The LightGBM quantile model is M4.7; it is not served until it beats B1 on the final hold-out.
- **Anomalies:** `baseline_recompute` builds the hour-of-week baseline; scoring and the H3 heatmap
  are planned.
- **LLM:** briefing and chat are planned; they will read curated views and never free-form SQL
  against the raw database.

### Deployment topology

```mermaid
flowchart TB
    subgraph Home [Home network]
        PI["Raspberry Pi<br/>collector + spool<br/>archive → R2"]
    end

    subgraph Tailnet [Tailscale tailnet]
        subgraph VM [Oracle A1 VM (Frankfurt)]
            K3S["k3s"]
            DB["db-0 + PVC<br/>/srv/airspace/db-data"]
            SVC["ingest-api · public-api<br/>stream · dagster · grafana · carbon"]
            K3S --- DB
            K3S --- SVC
        end
    end

    subgraph Future [Future public edge]
        CF["Cloudflare DNS + proxy"]
        PAGES["Cloudflare Pages<br/>VITE_API_BASE"]
        CADDY["Caddy + Origin CA<br/>api / ingest / grafana"]
    end

    PI -->|Tailscale| VM
    PAGES -->|HTTPS CORS| CF
    CF --> CADDY
    CADDY --> SVC
```

Today the VM is reachable **only over Tailscale**; no inbound ports are open to the internet. The
web app is not publicly deployed yet. The intended edge is Cloudflare DNS/Pages/Caddy with TLS,
CORS, an edge rate-limit rule and a firewall that allows 443 only from Cloudflare. See
[`docs/12-security-checklist.md`](docs/12-security-checklist.md) and
[`infra/cloudflare/README.md`](infra/cloudflare/README.md).

---

## Data and storage

- **Raw:** `raw.state_vectors` (one row per aircraft per snapshot) and `raw.opensky_flights`
  (daily flight lists). TimescaleDB hypertables; raw retention is 90 days.
- **Reference:** `ref.airports`, `ref.runways`, `ref.aircraft`, `ref.airlines`, `ref.countries`,
  `ref.h3_r4_country`, `ref.callsign_routes`.
- **Curated:** `core.flights` (one row per flight, observed arrival label), `core.metar`,
  `core.events`.
- **Gold:** `agg.traffic_h3_15m`, `agg.coverage_15m`, `agg.baseline_h3_how`, `ml.anomalies`,
  `ml.eta_predictions`, `ml.dest_predictions`.
- **LLM:** `llm.briefings`, `llm.chat_log`, `llm.v_*` views (planned).
- **Operations:** `ops.collectors`, `ops.ingest_batches`, `ops.job_runs`, `ops.dq_results`,
  `ops.model_runs`, `ops.stream_state`, `ops.carbon_readings`.

All internal units are SI (metres, m/s, seconds, UTC); the web UI converts to ft/kt/fpm only at
render time. `icao24` is lower-case hex, callsigns are trimmed, and empty callsigns are `NULL`.

Retention and roles are defined in [`docs/03-data-model.md`](docs/03-data-model.md). Jobs and the
ingest API are idempotent; derived rows have natural keys or are rebuilt in one transaction.

---

## Reliability and failure behaviour

| Failure | Behaviour |
|---|---|
| Home internet/collector outage | The spool keeps unsent batches; upload retries; a gap is visible in `ops.ingest_batches` and `collector_gap_check` writes a `collector_gap` event |
| Ingest rejection | The collector records the failed envelope; operators can inspect/retry; accepted batches are idempotent |
| Database unavailable | APIs return `503 database_unavailable`; the map/feed show the last data; Grafana and health checks show degraded |
| SSE disconnect | `EventSource` reconnects; the client fetches a fresh snapshot on reconnect |
| Missed snapshot notification | The stream-worker also re-checks every 60 seconds |
| Late data | The sessionizer watermark and `flights_rebuild` handle replays; `agg_backfill_refresh` refreshes late buckets |
| Collector gap | `collector_gap_check` creates an event; the Events tab shows it |
| Stale aircraft | `pos_age_s > 60` makes positions translucent; motion stops extrapolating stale/ground/slow aircraft |
| Job failure | `ops.job_runs` records `failed`; Dagster retries/ops dashboards surface it |
| Carbon signal down | The carbon reading tick fails; other jobs continue; the signal is simulated and never blocks the live map |

The live window is 10 minutes. The watermark for finalising flights is
`min(now() − 10 min, latest successful snapshot)` so a collector outage does not prematurely close
flights.

---

## Security

- No inbound internet ports today; SSH and HTTP are over Tailscale.
- Collector authentication uses a bearer key stored only as an argon2id hash in `ops.collectors`.
- Database roles are least-privilege: `ingest_writer`, `stream_worker`, `jobs`, `app_reader`,
  `llm_readonly`, `grafana_reader`, `backup`.
- `public-api` has CORS allow-lists plus a Pages-preview regex and an in-memory 60 requests / 10 s
  limiter keyed by `CF-Connecting-IP`; `/health` is exempt.
- The web build carries security headers in `web/public/_headers`; the CARTO key is client-side,
  local-only and must be domain-restricted.
- No secrets are committed. Production secrets live in the VM's `infra/.env` and GitHub Actions
  secrets.
- Before a public URL is shared, every item in the [M2 security checklist](docs/12-security-checklist.md)
  must be applied and verified on the real deployment.

---

## Observability

- **Health:** `GET /api/v1/health` checks the database and last snapshot age.
- **Stats:** `GET /api/v1/stats` powers the header and shows aircraft, snapshot age, collectors and
  rows today.
- **Grafana:** ops dashboard for rows/min, slot coverage and gaps; sustainability dashboard for the
  simulated carbon signal and readings; public Models dashboard planned.
- **Jobs:** every Dagster job writes `ops.job_runs` with window, status and `rows_out`.
- **Events:** collection gaps, DQ failures, squawks and go-arounds appear in `core.events` and the
  Events feed.
- **ML:** model runs/metrics will be exposed through `ops.model_runs` and model cards; MLflow itself
  remains private.

---

## Quickstart

### Prerequisites

- Python 3.12, [uv](https://docs.astral.sh/uv/)
- Node 24, pnpm 10
- Docker Desktop (local database/services) or access to the VM
- For the full live feed: the tailnet API at `airspace-vm:8001`

### Local fixture stack

```bash
# from the repository root
uv sync
bash infra/dev.sh up
```

This starts a synthetic fixture database (no live OpenSky access required), migrations, ingest-api,
public-api, stream-worker, carbon-signal and Grafana. Local passwords are written once to the
git-ignored `infra/.env.dev`.

```bash
cd web
pnpm install
cp .env.example .env
# optional: point the Vite proxy at the local API
# VITE_API_PROXY_TARGET=http://localhost:8001
pnpm dev
```

Open <http://localhost:5173>. The dev server proxies `/api` to the API, so no CORS is involved.

### Full stack on the VM

The VM runs single-node k3s. A deploy is triggered by a merge to `main` via
`.github/workflows/deploy.yml`; it joins the tailnet, SSHes with a forced-command key, pulls `main`
and runs `infra/deploy.sh`. The deploy builds/imports images, applies migrations before the new
code, applies `infra/` kustomize, and waits for rollout.

### Checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy libs
uv run pytest

cd web
pnpm lint
pnpm typecheck
pnpm test:run
pnpm build
```

---

## Demo

The recording guidelines and checklist are in [`docs/demo-script.md`](docs/demo-script.md): setup,
scene order, what to show, what to avoid, and post-production checks.

The short version:

1. Open the live map; show the header (`aircraft`, `snapshot age`, `collectors`) and the Events feed.
2. Click an aircraft: show the card, altitude/speed/V/S, the selected trail and destination estimate.
3. Hover a different aircraft to show the accent hover and pointer.
4. Scroll the Events feed and click a geolocated event: the map flies to it.
5. Shrink the viewport below 900 px: the panel becomes a bottom sheet; a fly-to collapses it.
6. Close with the architecture and the honest caveats: estimates, 90 s sampling, no safety use.

The video/recording link can be added here once recorded. The app itself is not publicly deployed
until the Cloudflare/security release gate is complete.

---

## Repository layout

```text
collector/            OpenSky collector, spool, uploader, flight lists
libs/airspace_common/ Shared settings, time/format, altitude, live-window constants
services/
  ingest/             ingest-api (batch validation and raw writes)
  api/                public-api (read endpoints, SSE, CORS/limits)
  stream/             stream-worker (snapshots → events)
  orchestrator/       Dagster jobs and schedules
  carbon/             simulated carbon-intensity signal
ml/                   shared ETA/destination features, baselines, evaluation, training
db/                   dbmate migrations, seeds, fixture, schema tests
infra/                compose, k3s manifests, deploy scripts, Grafana, Cloudflare notes
web/                  React + Vite + MapLibre + deck.gl app
docs/                 specs, decisions, task list, security checklist, demo script
.github/workflows/    CI, deploy, Pages
```

---

## Documentation

| Document | What it answers |
|---|---|
| [00 Overview](docs/00-overview.md) | Scope, success criteria, data limits, glossary |
| [01 Architecture](docs/01-architecture.md) | Components, hosting, deployment, security, sizing, cost |
| [02 Data sources](docs/02-data-sources.md) | OpenSky, METAR, reference data |
| [03 Data model](docs/03-data-model.md) | Schemas, tables, retention, roles |
| [04 Pipelines](docs/04-pipelines.md) | Collector, ingest, stream worker, Dagster jobs, DQ |
| [05 API contract](docs/05-api-contract.md) | Endpoints, payloads, CORS, rate limits |
| [06 ML](docs/06-ml.md) | Anomalies, ETA, destination, MLflow conventions |
| [07 LLM](docs/07-llm.md) | Briefing, text-to-SQL chat, guardrails, eval |
| [08 Frontend](docs/08-frontend.md) | Screens, layers, visual spec, performance budget |
| [09 Conventions](docs/09-conventions.md) | Tooling, git/PRs, migrations, secrets |
| [10 Roadmap](docs/10-roadmap.md) | Milestones, stretch order, open decisions |
| [11 Tasks](docs/11-tasks.md) | What exists, what is left, decisions made while building |
| [12 Security checklist](docs/12-security-checklist.md) | M2 public-launch gate |
| [Demo script](docs/demo-script.md) | Detailed recording storyboard and checklist |
| [ADRs](docs/adr/) | Architecture decision records |

The original one-page intent is in [`docs/CloudAI-project-intent.pdf`](docs/CloudAI-project-intent.pdf).

---

## Current milestones

| Area | State |
|---|---|
| Collection, ingest, database, k3s deploy | Working |
| Live map, smooth motion, aircraft card, trail, events paging/fly-to | Working |
| Destination route lookup + top-3 card | Working |
| ETA data/features/B0/B1; destination evaluation | In progress; ML review/promotion pending |
| Anomaly heatmap | Planned |
| Briefing / chat | Planned |
| Cloudflare Pages + public URL | Config in repo; external release gate pending |
| Carbon-aware controller | Signal/readings live; controller planned |

The authoritative status is [`docs/11-tasks.md`](docs/11-tasks.md). The project deliberately keeps
unfinished work out of the UI: ETA remains a placeholder until a model beats B1, and anomaly/LLM
panels remain placeholders until their data exists.

---

## Credits

- Flight data: [The OpenSky Network](https://opensky-network.org). Attribution is always visible in
  the app; the data is for non-commercial use.
- Aircraft registrations/types: the OpenSky aircraft database (non-commercial use).
- Airports and runways: [OurAirports](https://ourairports.com) (public domain).
- Airlines: [OpenFlights](https://openflights.org/data) (ODbL 1.0).
- Country borders: [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Weather: [aviationweather.gov](https://aviationweather.gov) and the Iowa Environmental Mesonet.
- Basemap: © CARTO © OpenStreetMap contributors; fallback OpenFreeMap Dark.
