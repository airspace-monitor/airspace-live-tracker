# Airspace Monitor · Demo Video Storyboard & Recording Script (M6.1)

**Target length:** 3:00–3:30 minutes · **Resolution:** 1920×1080 @ 60 fps · **Theme:** Dark mode  
**Presenters:** Alek Hanušić (Track B · Product, ML & LLM) & Dániel Csorba (Track A · Data Platform & Cloud)

---

## Pre-Recording Checklist

1. Open three browser windows/tabs side by side (clean bookmark bar, 100% zoom):
   - **Tab 1:** Live Airspace Monitor web app (Europe view, `zoom ~5`, centered on Vienna/Bratislava/Budapest)
   - **Tab 2:** Grafana (`airspace-vm:3001`) with **Airspace ops**, **Models**, and **Airspace sustainability** dashboards loaded
   - **Tab 3:** Terminal connected to `airspace-vm` (font size 16–18 pt) ready for `kubectl -n airspace get pods` and the carbon-override command
2. Confirm a fresh AI briefing is visible in the **Briefing** tab and at least 2–3 inbound flights appear on **Arrivals** (`VIE` / `BUD`).
3. Keep the OpenSky attribution footer visible throughout the recording.

---

## Shot-by-Shot Script

| Time | Screen / Action | Narration Talking Points |
|---|---|---|
| **0:00–0:25** | **Tab 1 — Live Map (Europe)**<br/>Show header (`9,800+ aircraft · snapshot Xs ago · 1/1 collectors`). Zoom smoothly into Central Europe (`zoom 7–8`) so smooth 60 fps dead-reckoning is visible. Click an airborne aircraft to open `AircraftCard` and its coloured altitude trail. | *"Airspace Monitor is a live cloud-and-AI platform built on free OpenSky ADS-B data. A Raspberry Pi at home polls global positions every 90 seconds, and our deck.gl map dead-reckons 10,000+ aircraft smoothly at 60 fps between snapshots. Clicking any aircraft shows its 60-minute trail, metric telemetry, and ML estimates."* |
| **0:25–0:55** | **Tab 1 — Aircraft Card & Arrivals Tab**<br/>Hover a **Likely destination** airport code to reveal the global `ref.airports` tooltip (name, IATA, country). Switch to the **Arrivals** tab (`VIE` / `BTS` / `BUD`), point out `p50`, `p10–p90` range, and countdown (`in 14m`). Click an arrival row so the map selects and flies to that plane. | *"Every airport code resolves worldwide on hover from our `ref.airports` table. On the right, our Arrival Board serves a conformal-calibrated LightGBM model for Vienna, Bratislava, and Budapest — achieving 1.65-minute median error, 33.5% better than the historical baseline, with calibrated 81.8% p10–p90 interval coverage."* |
| **0:55–1:25** | **Tab 1 — Anomaly Heatmap & Events Feed**<br/>Zoom back slightly to show H3 anomaly hexagons + Anomaly Legend. Switch to **Events**, click the `Go-arounds` filter pill, hover the `GO AROUND ⓘ` badge to show its meaning and exact trigger rule, then click an event to fly the map there. | *"Overlaying the map is an H3 resolution-4 unusual-traffic detector comparing 15-minute density against a 28-day hour-of-week baseline. In the live Events feed, users can filter by category, hover any event type to see why it triggered, and click to fly straight to the location."* |
| **1:25–2:05** | **Tab 1 — AI Briefing & Ask Chat**<br/>Open **Briefing** (show generated timestamp, model, grounded facts, countdown). Switch to **Ask**, click an example chip or ask: *"Which airline had the most arrivals into Vienna in the last 24 hours?"* Wait ~1s for the answer, then expand the collapsible **SQL** block and result table. | *"Every 30 minutes, Dagster extracts a compact facts JSON from Postgres and generates an airspace briefing checked by a deterministic number verifier — any hallucinated digit blocks publication. In Ask, natural-language questions are translated into read-only SQL restricted to six curated `llm.v_*` views via an AST allow-list, and every answer shows its exact SQL and table."* |
| **2:05–2:45** | **Tab 2 & Tab 3 — k3s, Carbon-Aware Ops & Grafana**<br/>Show `kubectl -n airspace get pods` (10 healthy workloads on single-node k3s). Show Grafana **Airspace ops** (224M+ rows, 9/9 green DQ checks) and **Airspace sustainability** (carbon curve, deferred job runs, gCO₂e per job, SLO compliance >99%). Optionally run `PUT /v1/override` to `420 gCO₂e/kWh` to show eco mode. | *"Everything runs on a single free-tier Oracle ARM VM under k3s, deployed automatically via GitHub Actions over Tailscale. Our simulated carbon signal drives two automatic reactions: a Dagster sensor defers heavy daily batch jobs into low-carbon hours, and a carbon-controller caps `public-api` scaling and halves briefing cadence during dirty hours — with an automatic SLO guardrail keeping live-map p95 latency under 200 ms."* |
| **2:45–3:10** | **GitHub README & Model Cards**<br/>Quickly pan across the README architecture diagram, model cards (`ml/eta`, `ml/anomaly`, `ml/destination`), and `infra/dev.sh` local quickstart. | *"All three models ship with honest model cards documenting real hold-out metrics and known failure modes — including receiver coverage gaps and callsign-lookup limits. Anyone can reproduce the full stack locally with `infra/dev.sh up`."* |

---

## Optional Live Carbon-Override Demo Commands (Tab 3)

```bash
# Trigger dirty grid (420 gCO2e/kWh) to demonstrate eco mode:
kubectl -n airspace exec deploy/carbon-controller -- python -c '
import httpx
r = httpx.put("http://carbon-signal:8002/v1/override",
              json={"intensity_g_kwh": 420, "until": "2026-12-03T18:00:00Z"})
print(r.status_code, r.text)
'

# Clear override to return to the deterministic curve:
kubectl -n airspace exec deploy/carbon-controller -- python -c '
import httpx
print(httpx.delete("http://carbon-signal:8002/v1/override").status_code)
'
```
