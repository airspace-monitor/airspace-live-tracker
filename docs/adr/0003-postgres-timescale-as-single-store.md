# ADR-0003 · PostgreSQL + TimescaleDB + PostGIS as the single live store

**Status:** accepted · 2026-10-27 · revised 2026-10-31

## Context
We need time-series storage (~11M rows/day), geospatial queries, relational joins with reference data, a read-only SQL surface for the LLM, and something cheap to run on one VM.

## Decision
One PostgreSQL 16 instance with TimescaleDB (hypertables, compression, continuous aggregates, retention) and PostGIS, using the `timescale/timescaledb-ha` image pinned to a TimescaleDB 2.19+ release. Dagster and MLflow keep their metadata in separate databases on the same instance. Older raw history stays in the collector's Parquet archives and is queried with DuckDB.

## Consequences
- One database to operate, back up and secure, and it speaks plain SQL, which suits the LLM and Grafana.
- Compression (~10×) and 90-day retention keep raw data at an estimated 30–35 GB; the VM has 200 GB ([01](../01-architecture.md#sizing)).
- TimescaleDB features we rely on (compression, continuous aggregates, policies) are not in the Apache-licensed build that managed clouds offer, so we self-host.
- Releases before the fix for timescale/timescaledb#7672 lose rows when inserting with `ON CONFLICT DO NOTHING` into compressed chunks; the pinned version and a CI test guard against it.
- Alternatives considered:
  - ClickHouse: faster analytics, but a second system with weaker geospatial and relational support.
  - Kafka + a data lake: unjustified at this scale.
  - Managed cloud Postgres: monthly cost and no Timescale compression.

## Sustainability
- **One engine instead of several.** One Postgres process serves time series, geospatial queries, relational joins, Dagster and MLflow metadata. A ClickHouse + Postgres or Kafka + lake design would keep several always-on processes and their memory busy on the same VM for the same work.
- **Store less, compute once.**
  - Compression shrinks raw rows 2.9× (measured).
  - 90-day retention bounds the disk.
  - Continuous aggregates (`agg.traffic_h3_15m`) are refreshed incrementally instead of recomputing densities from raw rows for each anomaly run.
  - Older history lives in Parquet on R2 and is read only when needed.
- **Trade-off:** the compression policy costs CPU every 12 h, and a query on compressed chunks decompresses them. Expensive one-off queries are run in bounded, day-sized windows. An unbounded ETA extract was killed by the pod's memory limit on 2026-11-30, and the per-day extractor replaced it.
