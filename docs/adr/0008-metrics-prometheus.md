# ADR-0008 · Metrics: plain Prometheus on k3s, fed by Alloy

**Status:** proposed · 2026-12-07 · approved by Dániel 2026-12-08, awaiting Alek's review · part of [14 Observability](../14-observability.md) · builds on [ADR-0005](0005-single-node-k3s.md)

## Context
- Grafana reads only Postgres today. There are no time series for request latency, errors, CPU, memory, disk or restarts, and therefore no alerts on them. Disk was at 79 % on 2026-12-07 and nothing would warn before it fills.
- One k3s node: 2 ARM cores at about 14 % use, 7.2 GB RAM available, 43 GB disk free. Disk is the tightest resource.
- Expected size: about 15 services and exporters, under 50k active series, 30-second scrapes. That is small for any time-series database.
- The project is a portfolio piece: the tools should be ones a reviewer recognises, configured in a way we can explain line by line.

## Decision
**What:** one Prometheus server (official `prom/prometheus` image, arm64) as a StatefulSet-style Deployment with a local volume. It stores metrics, evaluates recording and alerting rules, and sends alerts to Alertmanager ([ADR-0011](0011-alerting-and-slos.md)). It does **not** scrape: Grafana Alloy scrapes everything and pushes with `remote_write` ([ADR-0010](0010-telemetry-collection-alloy-otel.md)).

**How:**
- `infra/k8s/observability/prometheus.yaml`: flags `--web.enable-remote-write-receiver`, `--storage.tsdb.retention.time=30d`, `--storage.tsdb.retention.size=5GB`, `--enable-feature=exemplar-storage`. Requests 384 Mi, limit 1 Gi.
- Rules live in `infra/observability/rules/*.yaml` (hand-written, plus those Sloth generates) and are mounted from a ConfigMap. CI runs `promtool check rules` and `promtool test rules` on every PR.
- Cluster-internal Service only. Grafana reaches it in-cluster. The Pi's Alloy pushes to the VM's Alloy over the tailnet, never to Prometheus directly.
- Prometheus's own `/metrics` is scraped by Alloy, so a stalled TSDB is visible.

## Why this one
- **The standard.** PromQL, the exposition format and Alertmanager are what most engineers have used. Reviewers can read our rules without learning a dialect.
- **Rules are testable.** `promtool test rules` gives unit tests for alerts in CI. That is a concrete engineering habit we can show, not a claim.
- **Fits the budget.** At under 50k series it needs a few hundred MB of RAM and about 2–4 GB of disk for 30 days. The size cap stops it from competing with Postgres for disk.
- **Plain manifests, no operator.** Every flag is in our YAML, in the same Kustomize tree as the rest of the stack. Nothing is hidden behind CRDs.

## Alternatives considered

| Option | What it is | Why not for us |
|---|---|---|
| **VictoriaMetrics single-node** | Prometheus-compatible TSDB, about 2–5× less RAM and disk, MetricsQL superset of PromQL, has `vmalert` | The strongest alternative and our fallback if memory or disk gets tight. Not chosen because at under 50k series the savings are a few hundred MB, while alert rules then run in `vmalert` and MetricsQL differs from PromQL in edge cases. Swapping later is cheap: Alloy only changes its `remote_write` URL |
| **kube-prometheus-stack (Prometheus Operator)** | Helm chart with operator, Prometheus, Alertmanager, Grafana, node-exporter, kube-state-metrics, default rules and dashboards | Popular, but brings a second Grafana, many CRDs and webhooks, and about 1–1.5 GB of RAM on a 2-core node. Most default rules target multi-node control planes we don't have. It would also hide the config we want to be able to explain |
| **Grafana Cloud free tier** | Hosted Prometheus (Mimir), Loki and Tempo; 10k series, 50 GB logs, 14-day retention | No servers to run, but the series limit is close to our size, metrics leave our infrastructure, it is one more account, and there is less engineering to show. Monitoring that lives off the VM does survive a VM outage, so we use an external dead-man's switch instead ([ADR-0011](0011-alerting-and-slos.md)) |
| **InfluxDB / TimescaleDB for metrics** | Store metrics in our existing Postgres/Timescale | One store fewer, but service metrics would load the database we are trying to watch, and when Postgres is down so is its monitoring. PromQL-native alerting and exporters would have to be rebuilt |

## Sustainability
- About 400 MB of RAM and a few percent of one core on a node that already runs 24/7. No new machine.
- The size cap and 30-day retention bound disk use. Recording rules precompute the SLO series, so dashboards don't rescan raw data on every refresh.
- Better visibility lets us right-size requests and limits (several pods request far more than they use, see `kubectl top` on 2026-12-07), which frees capacity on the same node.

## Consequences
- One more stateful pod. If its volume is lost we lose up to 30 days of metrics, not data: the business facts stay in Postgres and its R2 backups. We do not back up Prometheus.
- Alloy is in the write path: if Alloy is down, nothing new arrives. The `Watchdog` alert and an `absent(up{job="alloy"})` rule cover this.
- **Revisit when:** RAM available drops below 2 GB or series exceed 150k (move to VictoriaMetrics), or a second node appears (consider the operator).
