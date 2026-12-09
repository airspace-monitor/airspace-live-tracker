# ADR-0009 · Logs in Loki, traces in Tempo, both single-binary on local disk

**Status:** proposed · 2026-12-07 · approved by Dániel 2026-12-08, awaiting Alek's review · part of [14 Observability](../14-observability.md)

## Context
- Every service already logs structured JSON with structlog. The logs are read with `kubectl logs`: they are lost when a pod restarts, can't be searched across services, and the Pi's logs never leave the Pi. During the 2026-11-13 outage the evidence was on the Pi itself.
- One batch crosses five processes (collector → ingest-api → Postgres → stream-worker → public-api SSE), with a `NOTIFY` hop in the middle. When the map is stale we can't say which hop is slow.
- Resource limits as in [ADR-0008](0008-metrics-prometheus.md): disk is the constraint (43 GB free).
- Log volume is modest: about 1–3 GB a week before compression, mostly per-request lines from the APIs and per-cycle lines from the stream-worker.

## Decision
**What:**
- **Loki** (`grafana/loki`, single-binary "monolithic" mode, filesystem storage, TSDB index) for logs, 14-day retention capped at 4 GB.
- **Tempo** (`grafana/tempo`, single binary, local storage) for traces, 7-day retention capped at 2 GB.
- Both cluster-internal, written to only by Alloy ([ADR-0010](0010-telemetry-collection-alloy-otel.md)), read by Grafana.

**How:**
- `infra/k8s/observability/loki.yaml`, `tempo.yaml`, each a single replica with a local volume like the database ([ADR-0005](0005-single-node-k3s.md)).
- **Loki labels:** `service`, `namespace`, `pod`, `host`, `level`. Nothing per request: `icao24`, route and `trace_id` stay inside the JSON line and are parsed with `| json` at query time. This keeps the index small, which is how Loki is meant to be used.
- **Grafana links:** a Loki *derived field* turns `trace_id` into a Tempo link; Tempo's *trace to logs* opens the matching Loki lines; Prometheus exemplars on latency histograms open example traces. This three-way link is the main payoff.
- **Retention:** Loki's compactor deletes by age; Tempo's compactor by `block_retention`. Both also have a disk-size alert ([14 alerts](../14-observability.md#alerts-first-set)).
- **Redaction:** before a line is written (structlog processor) and again in Alloy. See [14](../14-observability.md#logs).

## Why this one
- **Cheap to run.** Loki indexes only labels, not full text, so a small single node handles our volume in a few hundred MB of RAM. Tempo stores traces as compressed blocks with no index database.
- **One UI.** Metrics, logs and traces sit in the Grafana we already run, with click-through between them. Debugging becomes "alert → dashboard → exemplar trace → its logs" without leaving one tool.
- **Same family as Alloy and Grafana.** Config formats, labels and docs line up, so there is less glue to write.

## Alternatives considered

| Option | What it is | Why not for us |
|---|---|---|
| **Elasticsearch/OpenSearch + Kibana (ELK)** | Full-text indexed logs, the long-time standard | A JVM cluster wants 2–4 GB of heap for itself and indexes every word, which costs disk we don't have. Full-text search is more than we need when the logs are already structured JSON |
| **VictoriaLogs** | Newer, very light log store with LogsQL and a Grafana plugin | Lighter than Loki and a good fit for small nodes, but younger, with a smaller ecosystem and weaker trace correlation in Grafana. Good fallback if Loki's memory becomes a problem |
| **Jaeger (v2) for traces** | The CNCF tracing backend, now built on the OpenTelemetry Collector | Mature and well-known, with its own UI. We would run a separate UI, or use it as a Grafana datasource without Tempo's trace ↔ logs ↔ metrics links. Badger or Elasticsearch storage adds its own tuning |
| **No tracing, only logs with a batch id** | Put `batch_id` in every log line and search for it | Gets about 70 % of the value for almost no cost, and we do it anyway (the id goes into log lines). Without spans we get no per-hop timing, no latency breakdown and no exemplars |
| **Status quo (`kubectl logs`)** | Read pod logs by hand | Free, but logs disappear on restart, there is no search across services and nothing from the Pi |

## Sustainability
- About 400 MB of RAM together and 6 GB of disk at the caps, on the existing node.
- Tail sampling ([ADR-0010](0010-telemetry-collection-alloy-otel.md)) keeps 10 % of normal public-api traces but every slow or failed one, so storage goes to the traces worth reading.
- Short retention (14 and 7 days) matches how far back we actually debug. Long-term facts stay in Postgres.

## Consequences
- Two more stateful pods, neither backed up: losing them loses recent logs and traces, not data.
- Logs are now kept for 14 days, so they become data we hold. The redaction rules and the [security checklist](../12-security-checklist.md) must cover them: no secrets, no visitor IPs beyond what Cloudflare already logs.
- Developers must keep labels low-cardinality. A code review rule: a new Loki label or metric label holding an id is a bug.
- **Revisit when:** log volume passes about 10 GB a week, or Loki's memory goes above 512 Mi (try VictoriaLogs).
