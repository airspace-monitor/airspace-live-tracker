# ADR-0007 · ML and LLM stack: LightGBM and statistics on the VM, MLflow registry, a free OpenAI-compatible LLM

**Status:** accepted · 2026-12-03 · records choices made while building M4 and M5 ([06](../06-ml.md), [07](../07-llm.md))

## Context
- The course grades AI integration and how sustainable it is, not model tuning. Everything runs on one 2-core ARM VM with 12 GB RAM and no GPU ([ADR-0004](0004-hosting-oracle-free-tier.md), [ADR-0005](0005-single-node-k3s.md)), at €0.
- The ML questions:
  - Is traffic in a cell unusual for this hour of the week?
  - When will an inbound flight touch down?
  - Where is a flight going?
- The data is tabular: about 50k labelled ETA rows a week, and densities per H3 cell and 15-minute bucket.
- The LLM features (a briefing every 30 minutes and a text-to-SQL chat) need a capable model, but the project has no budget for a paid API.

## Decision
- **Anomalies: robust statistics, not a learned model.** Median and MAD per cell and hour of week (`baseline_recompute`, daily), with a robust z-score per bucket (`anomaly_scoring`, every 15 minutes). There is no ground truth, so it is evaluated by synthetic injection and a real hold-out.
- **ETA: LightGBM quantile regression.** Three gradient-boosted models (p10, p50, p90), trained weekly on CPU (`train_eta`, Sunday 03:00). The interval is calibrated with split conformal prediction (CQR). It must beat a 25 km distance-band median (B1) on a whole-flight time split before it may be served.
- **Destination: route lookup.** The top 3 destinations for a callsign over the last 28 days of OpenSky flight lists. It has no model to train and is evaluated against the nearest-airport baseline.
- **Model lifecycle: MLflow on the VM, tailnet only.**
  - Every training run logs its data window, features, metrics, baselines and artifact.
  - A challenger becomes `eta@champion` only if it beats both B1 and the current champion on the same hold-out.
  - The stream-worker reloads the champion every 10 minutes, so a better model is exchanged without a deploy.
  - `ops.model_runs` feeds the public Grafana Models dashboard.
- **LLM: provider-agnostic OpenAI-compatible client, Groq free tier by default** (`openai/gpt-oss-120b`).
  - The model writes prose from facts computed in SQL, and a deterministic number check rejects any number not in the facts.
  - Chat SQL passes an AST allow-list and runs as the read-only `llm_readonly` role with a timeout.
  - Without a key, both features switch off cleanly.

## Sustainability
- **Right-sized models.** Medians and a few hundred boosted trees train in minutes on two ARM cores and predict in microseconds per row; inference runs inside the existing stream-worker. Deep models or a GPU node would multiply energy for tabular data where gradient boosting is the established strong choice.
- **Train rarely, serve cheaply.**
  - ETA trains once a week, at night.
  - The anomaly baseline (daily) and route table (daily) are carbon-deferrable: they wait for a greener hour before a 12 h deadline ([ADR-0006](0006-carbon-aware-operations.md)).
  - Every run's energy and gCO₂e are recorded in `ops.job_runs`.
- **No wasted retraining.** The promotion rule keeps the champion when a challenger is not better, and the stream-worker only reloads when the alias changes.
- **Bounded extracts.** Training data is extracted one day at a time with fixed time bounds. A single 28-day query was killed by the database pod's memory limit on 2026-11-30.
- **LLM calls are few and hosted.**
  - The briefing runs every 30 minutes, hourly in eco mode.
  - Chat is capped at 10 questions per hour per IP and 200 per day.
  - Running a 120B-parameter model ourselves would need hardware we don't have. A hosted model on shared, highly utilised inference hardware is the more efficient option at this volume.
  - We cannot measure the provider's energy, so LLM calls are not in our gCO₂e figures. This is a stated limit.

## Consequences
- All ML runs on the existing VM at no extra cost, and its energy is measured like every other job.
- Model quality is honest and reproducible: baselines, a whole-flight split, MLflow runs and model cards (`ml/*/MODEL_CARD.md`). The ETA model's p50 MAE is 1.655 min against B1's 2.490 min, with p10–p90 coverage of 0.818 on the hold-out.
- The free LLM tier has limits per model: for `gpt-oss-120b`, 30 requests per minute, 1,000 requests and 200k tokens per day, and 8k tokens per minute. Briefings and chat share them, so heavy chat use can return HTTP 429. Moving the briefing to a smaller model (`openai/gpt-oss-20b`) gives it its own quota. A paid provider is an env-var change.
- Alternatives considered:
  - **Isolation Forest or STL for anomalies:** kept as stretch v2. Without labels, a statistical baseline is easier to explain and to evaluate.
  - **Deep sequence models for ETA (LSTM, transformers):** more compute, a GPU, and harder to explain, for tabular features with 90 s sampling.
  - **Anthropic Claude as the LLM** (the first plan): strong tool use, but it needs paid credit. The client stays compatible, so it can be switched back.
  - **A self-hosted LLM (Ollama on the VM):** private and free, but a 7–8B model on two ARM cores is slow and competes with the database for CPU and memory.
  - **Managed ML platforms (SageMaker, Vertex AI):** paid, and they move data off the VM for models that train in minutes.
