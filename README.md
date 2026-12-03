# Airspace Monitor

> Working title. Team: Alek Hanušić & Dániel Csorba. MSc Cloud & AI project, also built as a portfolio piece for AI and Data Engineering roles.

A live world map of aircraft, with predictions and an AI assistant on top. We collect flight data from the OpenSky Network, store it in the cloud, spot unusual traffic, predict arrival times for Vienna, Bratislava and Budapest, and let an AI summarise the airspace and answer questions about it.

## How it works

1. **Collect:** a computer at home fetches the position of every aircraft OpenSky can see, every 90 seconds, and saves each response locally before uploading it. It runs at home because OpenSky blocks requests from data centres.
2. **Process:** a cloud server, running the services as Kubernetes workloads on k3s, stores the positions, works out flights, spots unusual traffic and predicts arrivals.
3. **Show:** a website with the live map, an arrival board, an alert feed, an AI summary and an AI chat.

**Stack:** Python, FastAPI, PostgreSQL with TimescaleDB and PostGIS, Dagster, MLflow, LightGBM, Grafana, OpenAI-compatible LLM (Groq), React, MapLibre, deck.gl, Docker, Kubernetes (k3s), GitHub Actions.

## What we're building

**Core:**
- Data collection that survives outages: anything already fetched is kept, and gaps are recorded.
- Live map with planes moving smoothly between updates, coloured by altitude.
- Unusual-traffic heatmap: areas that are busier or quieter than usual for that time of the week.
- Alert feed: emergencies, aborted landings, unusual traffic, collection gaps.
- Arrival board for Vienna, Bratislava and Budapest, with each arrival time shown as a range.
- A best guess of where each flight is going.
- AI airspace summary every 30 minutes, built only from facts in our database.
- AI chat that answers questions in plain English and shows the database query behind each answer.
- Public dashboards showing data collection health and model results.
- Carbon-aware operations: a simulated carbon signal makes heavy jobs wait for cleaner hours and switches services to an eco mode, with emissions per job on a dashboard.

**Stretch, only if time allows:** a smarter destination guess, a smarter unusual-traffic model, holding-pattern alerts, self-hosted map tiles.

## Known limits

| Limit | What we do |
|---|---|
| OpenSky only sees what its volunteers' receivers hear, so a receiver going offline looks like a traffic drop | "Unusually quiet" areas are labelled as possibly a coverage gap |
| Planes don't broadcast where they're going | Destinations are shown as the top 3 guesses, labelled as estimates |
| We see each plane only every 90 seconds | Arrival times are shown as ranges, accurate to about a minute at best |
| No airline schedules or air-traffic-control data | Arrival times far from the airport have wider ranges |
| Collection depends on home internet | Gaps are shown openly on the dashboard and in the feed |
| The AI chat won't always be right | Every answer shows its query; we test it against a fixed question set and aim for 80% correct |

## Status

Weeks 6–7 of 8. The collector has been running since 2026-10-29 (24/7 on a Raspberry Pi since 2026-11-07), and the full platform — k3s, TimescaleDB, carbon-aware operations, live map, anomaly detection, CQR-calibrated ETA, destination estimates, and the M5 LLM briefing & chat layer — is built. Remaining work is final polish, demo video, and report ([task list](docs/11-tasks.md)).

## Documentation

The documents in `docs/` define the system, and code follows them. A change to a table, endpoint or pipeline updates the matching document in the same pull request.

| Doc | What it answers |
|---|---|
| [00 Overview](docs/00-overview.md) | Scope (core vs stretch), success criteria, data limits, glossary |
| [01 Architecture](docs/01-architecture.md) | Components, hosting, deployment, security, sizing, cost |
| [02 Data sources](docs/02-data-sources.md) | OpenSky, METAR, reference data |
| [03 Data model](docs/03-data-model.md) | Databases, schemas, tables, retention, roles |
| [04 Pipelines](docs/04-pipelines.md) | Collector, ingest, stream worker, scheduled jobs, catch-up, data quality |
| [05 API contract](docs/05-api-contract.md) | Every HTTP endpoint and payload |
| [06 ML](docs/06-ml.md) | Unusual traffic, ETA, destination, MLflow conventions |
| [07 LLM](docs/07-llm.md) | Briefing, text-to-SQL chat, guardrails, evaluation |
| [08 Frontend](docs/08-frontend.md) | Screens, map layers, visual spec |
| [09 Conventions](docs/09-conventions.md) | Repo layout, tooling, CI/CD, migrations, secrets |
| [10 Roadmap](docs/10-roadmap.md) | Milestones, stretch order, open decisions |
| [11 Tasks](docs/11-tasks.md) | What exists, what is left, decisions made while building |
| [ADRs](docs/adr/) | Architecture decision records |

The original one-page intent is in [docs/CloudAI-project-intent.pdf](docs/CloudAI-project-intent.pdf).

## Data and credits

- Flight data: [The OpenSky Network](https://opensky-network.org). The attribution is always visible in the app.
- Aircraft registrations and types: the [OpenSky aircraft database](https://opensky-network.org) (non-commercial use).
- Airports and runways: [OurAirports](https://ourairports.com) (public domain).
- Airlines: [OpenFlights](https://openflights.org/data) (ODbL 1.0).
- Country borders: [Natural Earth](https://www.naturalearthdata.com) (public domain).
- Weather: [aviationweather.gov](https://aviationweather.gov) and the Iowa Environmental Mesonet.
- Basemap: © CARTO © OpenStreetMap contributors.
