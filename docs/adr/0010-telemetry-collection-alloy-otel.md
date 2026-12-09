# ADR-0010 · Instrumentation and collection: `prometheus_client` metrics, OpenTelemetry traces, Grafana Alloy as the one collector

**Status:** proposed · 2026-12-07 · approved by Dániel 2026-12-08, awaiting Alek's review · part of [14 Observability](../14-observability.md)

## Context
- Two questions: **how services produce telemetry** (which libraries in our Python code), and **how it gets to the stores** (what scrapes, tails and forwards).
- Producers: six Python services on the VM (FastAPI, plain asyncio, Dagster), the collector on the Pi in Docker, and infrastructure exporters.
- The Pi is outside the cluster, behind home internet, and reaches the VM only over the tailnet. Its connection drops sometimes, which is why the collector already spools to disk ([ADR-0001](0001-home-collectors-push-to-cloud.md)).
- Today: structlog JSON logs only. The carbon-controller is the only code that reads metrics (from metrics-server).

## Decision
**What:**
1. **Metrics: `prometheus_client`** in every service, exposing `/metrics` (OpenMetrics format, with exemplars carrying the trace id).
2. **Traces: OpenTelemetry Python SDK** with auto-instrumentation for FastAPI, httpx and psycopg, exporting OTLP.
3. **Logs:** structlog JSON to stdout as now, plus `trace_id` and `span_id` fields.
4. **Collection: Grafana Alloy**, one instance on the VM (a Deployment with host log mounts) and one on the Pi (a container in `collector/compose.yml`). Alloy scrapes metrics, receives OTLP, tails logs, tail-samples traces and forwards each signal to Prometheus, Loki and Tempo.

**How:**
- `libs/airspace_common/telemetry.py` exposes `setup_telemetry(service_name)`, so every service gets the same metrics registry, tracer, resource attributes (`service.name`, `deployment.environment`, `host.name`) and log fields. Tested with an in-memory span exporter.
- Alloy config in `infra/observability/alloy/vm.alloy` and `pi.alloy`:
  - `discovery.kubernetes` + `prometheus.scrape` for pods annotated `prometheus.io/scrape: "true"`, the kubelet's cAdvisor and the exporters;
  - `otelcol.receiver.otlp` → `otelcol.processor.tail_sampling` (keep errors, keep > 500 ms, 10 % of the rest for public-api, 100 % for batch traces) → Tempo;
  - `loki.source.kubernetes` → redaction stage → Loki;
  - on the Pi: `prometheus.exporter.unix` (host metrics, no separate node-exporter), the collector's `/metrics`, Docker logs and OTLP, all forwarded to the VM Alloy over the tailnet. Alloy's write-ahead log buffers about 2 h if the tailnet drops.
- Trace context across `NOTIFY`: ingest-api stores the batch's `traceparent` in a new nullable `ops.ingest_batches.traceparent` column (forward-only migration, safe with the running code). The stream-worker opens its span with a link to it. [03](../03-data-model.md) changes once this ADR is accepted.
- New env vars in `.env.example`: `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_SAMPLER_ARG`, `METRICS_PORT`.

## Why this one
- **Each signal uses the library that is most standard for it.** Prometheus client metrics are what every reviewer expects to see: a `/metrics` page you can `curl`, exact metric names, native histograms and exemplars. OpenTelemetry is the standard for traces, with auto-instrumentation and W3C context propagation across our HTTP hops.
- **One collector, two places.** Alloy is a single binary that scrapes Prometheus targets, runs OpenTelemetry Collector components and ships logs. Without it we would run Prometheus scraping, an OTel Collector and a log shipper side by side. The same tool on the VM and the Pi means one config language.
- **Resilient at the edge.** The Pi side has its own buffer, which matches how the collector itself already works.
- **Promtail is no longer an option:** Grafana deprecated it in favour of Alloy (end of life 2026-03-02).

## Alternatives considered

| Option | What it is | Why not for us |
|---|---|---|
| **OpenTelemetry for all three signals** (SDK metrics + OTel Collector) | One SDK, vendor-neutral, push model over OTLP | The "pure" modern answer, and we could switch later. Not chosen because the Python OTel metrics API is more verbose, metric names get translated on the way to Prometheus (dots, unit suffixes), and there is no `/metrics` to `curl` when debugging. Traces already use OTel, so the move later is small |
| **OpenTelemetry Collector (contrib) instead of Alloy** | The CNCF reference collector, also able to scrape Prometheus targets and tail files | A good, neutral option. Alloy *embeds* the same OTel components, and adds native Prometheus scraping, Loki pipelines, clustering and a debug UI, and it is configured the same way as the rest of the Grafana stack we run. Choosing the OTel Collector would mean a separate log shipper or more contrib configuration |
| **Prometheus scrapes directly; Fluent Bit ships logs; OTel Collector for traces** | Three specialised tools | Each is excellent, but that is three configs and three things to monitor on a 2-core node, for the same result |
| **OpenTelemetry Operator with zero-code injection** | Operator injects auto-instrumentation into pods via a webhook | No code changes, but an operator, cert-manager and webhooks on a single small node, and behaviour hidden from the repo. We want instrumentation visible in our own code |

## Sustainability
- Alloy on the VM: about 130 MB of RAM and a few millicores. On the Pi: about 80 MB. The Pi needs no separate node-exporter.
- Tail sampling drops roughly 90 % of normal API traces before they are stored or sent anywhere.
- Instrumentation overhead in the services is small (a counter increment and a span per request); we will compare p95 latency before and after O4 and record it.

## Consequences
- Every service imports `airspace_common.telemetry`; a new service that forgets it gets no metrics. A CI test checks that each service's app exposes `/metrics`.
- One schema change (`ops.ingest_batches.traceparent`) and a small change in the collector's upload code. Old collectors that send no `traceparent` still work: the column is nullable.
- Alloy becomes important: if it stops, telemetry stops (but the application does not). It is alerted on with `absent()` and by the `Watchdog`.
- **Revisit when:** OpenTelemetry Python metrics become the simpler option, or we add a non-Python service (then OTel for everything).
