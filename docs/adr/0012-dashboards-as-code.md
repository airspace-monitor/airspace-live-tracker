# ADR-0012 · Dashboards as code with the Grafana Foundation SDK (Python)

**Status:** proposed · 2026-12-07 · approved by Dániel 2026-12-08, awaiting Alek's review · part of [14 Observability](../14-observability.md)

## Context
- Three dashboards (`infra/grafana/dashboards/ops.json`, `models.json`, `sustainability.json`) are exported JSON, provisioned from files. `infra/grafana/check_queries.py` runs their SQL against a test database in CI.
- The observability phase adds about six more dashboards on three new datasources, with shared rows (RED per service, SLO panels) repeated across them.
- Exported JSON is hard to review: a one-panel change produces hundreds of changed lines of ids, grid positions and defaults. Copy-pasted panels drift apart.

## Decision
**What:** dashboards are Python code using the **Grafana Foundation SDK** (`grafana-foundation-sdk`, the builder library Grafana publishes for its dashboard schema). A build step writes the JSON that Grafana provisions; the JSON is generated, never edited by hand.

**How:**
- `infra/grafana/dashboards_src/` holds one module per dashboard plus `common.py` with reusable builders: `red_row(service)`, `slo_panel(slo)`, `use_row(host)`, standard units, colours and thresholds.
- `uv run python -m dashboards build` writes `infra/grafana/dashboards/*.json`. CI rebuilds and fails if the committed JSON differs, so the generated files stay in git for review and for provisioning.
- `check_queries.py` keeps testing the SQL panels; a new check sends each PromQL and LogQL query to a throwaway Prometheus/Loki in CI to catch syntax errors.
- Existing JSON dashboards are migrated one at a time (rollout step O8).
- **Spike first:** check that the SDK version matching Grafana 12.4 covers every panel type we use (geomap, state timeline). If it doesn't, fall back to Grafonnet (below).

## Why this one
- **Python fits the repo.** Same language, uv, ruff and pytest as everything else, typed builders, and unit tests for helpers. No new language for the team.
- **Reuse.** One `red_row()` used by every service means a fix lands everywhere and dashboards look consistent.
- **Reviewable diffs.** A PR shows "added p99 to `red_row`" in a few lines of Python, with the generated JSON as a secondary diff.
- **It follows Grafana's own schema**, so new panel options arrive with new SDK versions.

## Alternatives considered

| Option | What it is | Why not for us |
|---|---|---|
| **Grafonnet (Jsonnet)** | Grafana's long-standing Jsonnet library, generated from the same schema | Mature and widely used. Not chosen because Jsonnet is a language neither of us uses elsewhere, with its own toolchain (`jb`, `jsonnet`) and weaker editor support. It is the fallback if the Python SDK is missing something |
| **Terraform / OpenTofu Grafana provider** | Manages dashboards, folders, alerts and datasources through Grafana's API | Good for managing a Grafana *instance*, but dashboards are still JSON blobs inside it, and it needs state and API credentials in CI. Worth considering if we adopt OpenTofu for the rest of the infrastructure later |
| **Status quo: exported JSON + query checks** | Edit in the UI, export, commit | Fastest for one-off changes, and our SQL checks already catch broken queries. It doesn't scale to nine dashboards with shared rows, and diffs can't really be reviewed |

## Sustainability
- A build step in CI that takes seconds; nothing runs in production. No effect on the node.

## Consequences
- Editing in the Grafana UI becomes a prototyping step: changes are ported back into Python, or CI reverts them on the next deploy. Provisioned dashboards are set to read-only to make that clear.
- One more build step before deploy; it runs in the existing CI job.
- This is the lowest-priority decision of the phase (step O8). Metrics, alerts and SLOs come first.
- **Revisit when:** the SDK lags Grafana versions we need, or we move dashboards to Terraform together with the rest of the infrastructure.
