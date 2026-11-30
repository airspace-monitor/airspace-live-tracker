# Demo script and recording guide

This is the recording script for the Airspace Monitor demo. It is written for a **3:30–4:00**
screen recording and can also be used live.

The goal is to show the product, the system behind it, and the honest limits — not to claim that
every planned feature is finished.

## Audience

- MSc assessors who want to see a working cloud + data + frontend system.
- Data/AI hiring managers who care about the architecture and evaluation discipline.
- Teammates who need a reproducible walkthrough.

## What the recording must show

1. A live map with aircraft, smooth motion and altitude colours.
2. Clicking an aircraft: card, trail, destination estimate.
3. Events paging and map fly-to.
4. The mobile responsive layout.
5. The system architecture and the data path behind the UI.
6. The honest limitations: estimates, 90-second sampling, no safety use.

## Before recording

### 1. Start the web app

```bash
cd web
pnpm install
cp .env.example .env
pnpm dev
```

Open <http://localhost:5173>.

The dev proxy should point at the tailnet API by default. If you need a local fixture instead:

```bash
bash infra/dev.sh up
cd web
VITE_API_PROXY_TARGET=http://localhost:8001 pnpm dev
```

### 2. Prepare the browser

- Use a clean Chrome/Edge profile or a dedicated demo window.
- Hide bookmarks, extensions, and unrelated tabs.
- Set browser zoom to **100%**.
- Close DevTools and terminal windows that contain secrets.
- Use a **1440×900** window for desktop scenes and resize to **764×900** for mobile.
- Make sure the live data is recent: the header should show a snapshot age under ~2 minutes.
- If the Events feed has no geolocated event, choose another time or use the fixture database.

### 3. Check the critical paths once

- Map tiles render.
- Aircraft icons are visible.
- Clicking an aircraft opens the card.
- The selected aircraft has a trail.
- The destination section either shows bars or the explicit placeholder.
- An event with a location button exists.
- The bottom sheet collapses after an event fly-to.

### 4. Recording setup

- 1080p or 1440p, 30 fps.
- System audio muted; add narration in post-production or record voice separately.
- Record the browser **and** a short architecture slide/README section.
- Keep the cursor visible and move it deliberately.
- Do not show API keys, `infra/.env`, tokens, or private SSH details.

## Recording timeline

### 0:00–0:15 — Title

**Visual:** Title card or the top of the README architecture section.

**Narration:**

> Airspace Monitor is a live map of European air traffic. It collects OpenSky data every 90
> seconds, stores it in TimescaleDB, and serves a map, an event feed, aircraft cards and
> destination estimates. This demo shows the product and the system behind it.

**Do not** spend time on the title; get to the map quickly.

### 0:15–0:35 — The live map

**Action:**

1. Show <http://localhost:5173>.
2. Point at the header: aircraft count, snapshot age, collectors.
3. Pan/zoom once, slowly.

**Narration:**

> The map is built with MapLibre and deck.gl. Aircraft are coloured by altitude and dead-reckoned
> between the 90-second snapshots, so they move continuously rather than jumping. The header shows
> the current snapshot age and collector health.

**What to point out:**

- altitude colours;
- the zoom label updates after zoom/fly-to;
- the Events feed on the right.

### 0:35–1:05 — Aircraft card, trail and destination

**Action:**

1. Click a visible aircraft.
2. Hold still for a moment so the card and trail appear.
3. Point at the card fields.
4. Move the pointer over another aircraft to show the accent hover.

**Narration:**

> Clicking an aircraft selects it. The card shows the callsign, type, registration and airline,
> plus altitude, speed and vertical rate in the units people expect: feet, knots and feet per
> minute. The accent ring and trail show the selected aircraft and its recent track.
>
> The destination section is a route-history estimate: for this callsign, we look at the last 28
> days of OpenSky flight lists and show the top three arrival airports as historical shares. It is
> labelled “estimate”, not a certainty. If the callsign has no route history, the card says that
> instead of inventing one.

**If there is no destination data:** say so explicitly and point at the placeholder. Do not fake it
for the recording.

### 1:05–1:35 — Events paging and fly-to

**Action:**

1. Scroll the Events feed or click **Load older events**.
2. Point at the event count increasing.
3. Click an event title that has a location.
4. Let the map fly to it (about 1.2 s).

**Narration:**

> Events include squawks, go-arounds and collection gaps. The feed uses the API’s cursor, not a
> fixed list, so older pages load without duplicates. An event with coordinates can fly the map to
> its location. Events without a location stay as text.

**What to point out:**

- the cursor paging;
- the event severity/type;
- the map movement and zoom;
- the zoom chip updating after the fly-to.

### 1:35–2:00 — Mobile layout

**Action:**

1. Resize the browser to **764×900**.
2. Show the map plus the bottom sheet.
3. Click a geolocated event, or manually collapse the sheet.
4. Point out that the sheet collapses so the map is visible.

**Narration:**

> Under 900 pixels the side panel becomes a bottom sheet. A fly-to collapses the sheet so the
> target is not hidden behind it. The map, card and event feed still work at mobile width.

### 2:00–2:30 — Architecture

**Visual:** Show the README architecture diagram, or a slide captured from it.

**Narration:**

> The data path has two sides. The home Raspberry Pi collector polls OpenSky every 90 seconds,
> writes to a local spool first, and uploads idempotent batches to the ingest API over Tailscale.
> The VM runs TimescaleDB and PostGIS on single-node k3s. The orchestrator runs the sessionizer,
> flight labels, routes, METAR, destination inference, aggregates and backups. The public API is
> read-only and uses `app_reader`; the browser never sees the database.
>
> The live path is: snapshot → `NOTIFY new_snapshot` → stream-worker → event feed and SSE → React.
> The batch path is: state vectors → sessions/flights → labels/routes → destination and ETA
> training/evaluation.

**Point at** the component table, not every box.

### 2:30–3:00 — ML and evaluation discipline

**Narration:**

> The destination estimate is a deterministic route lookup, not a trained model. For ETA, the
> training rows are snapshots of flights with an observed touchdown, filtered by an inbound
> candidate rule. B0 is distance divided by ground speed. B1 is the historical median for the same
> airport and 25 km band. A model only earns promotion if it beats B1 on a time-based hold-out.
>
> The current model work is in review. The UI keeps ETA as a placeholder until a model is actually
> promoted. That is deliberate: a polished number that has not been evaluated would be worse than
> an honest placeholder.

**Do not** quote provisional metrics as final. If showing a number, say “provisional”.

### 3:00–3:15 — Security and closing

**Narration:**

> The VM has no inbound internet ports today; access is over Tailscale. The public API has CORS,
> rate limiting and least-privilege database roles. The public Pages URL is still gated by the
> Cloudflare and firewall checklist. The project is built to make the safe state visible, not to
> hide the unfinished parts.

**Closing line:**

> Airspace Monitor turns a noisy stream of aircraft positions into a live product — with the
> architecture and evaluation needed to trust what it shows.

## Caption/subtitle text

Short captions for accessibility:

- `Live map · 90-second OpenSky snapshots`
- `Aircraft card · altitude, speed, vertical rate`
- `Destination estimate · callsign route history`
- `Events · cursor paging and map fly-to`
- `Mobile · bottom sheet collapses for fly-to`
- `Collector → ingest → TimescaleDB → API → map`
- `ETA · B0/B1 baselines before any model`
- `No public URL until the security gate is complete`

## Post-production checklist

- [ ] 1080p or better; 30 fps.
- [ ] No secrets, tokens, private hostnames, or personal data visible.
- [ ] Attribution (“Data: The OpenSky Network · Map © CARTO © OpenStreetMap”) visible.
- [ ] Mention that the app is an estimate, not a safety-of-flight system.
- [ ] Label any provisional ML metric as provisional.
- [ ] Add captions or a transcript.
- [ ] Add the final video URL to the README Demo section.
- [ ] Keep the raw recording out of git; host it on Loom/YouTube and link only the URL.

## Fallback if live data is unavailable

Use the synthetic fixture stack:

```bash
bash infra/dev.sh up
cd web
VITE_API_PROXY_TARGET=http://localhost:8001 pnpm dev
```

If the fixture has no aircraft for a scene, use a still screenshot and narrate the expected state;
never present a fabricated live map as real data.

## Files referenced

- [`README.md`](../README.md) — architecture and quickstart.
- [`docs/08-frontend.md`](08-frontend.md) — UI specification.
- [`docs/05-api-contract.md`](05-api-contract.md) — API/SSE contract.
- [`docs/06-ml.md`](06-ml.md) — ETA/destination evaluation.
- [`docs/12-security-checklist.md`](12-security-checklist.md) — public-launch gate.
