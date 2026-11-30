# Demo recording guidelines

A short checklist for recording the Airspace Monitor demo. Keep the recording concise and show
what actually works; do not present planned features or provisional metrics as finished.

## Audience

- MSc assessors.
- Data/AI hiring managers.
- Teammates who need a reproducible walkthrough.

## Before recording

- Start the web app from `web/` with `pnpm dev`, or use the fixture stack from `infra/dev.sh`.
- Confirm the header shows recent data: aircraft count, snapshot age and collector count.
- Check the critical paths once:
  - map tiles render;
  - aircraft are visible;
  - clicking an aircraft opens the card;
  - the selected aircraft shows a trail;
  - the destination section shows bars or an explicit placeholder;
  - at least one event has a location and can fly the map;
  - the bottom sheet collapses after a mobile fly-to.
- Use a clean browser window at 100% zoom; hide bookmarks, extensions and unrelated tabs.
- Close terminals or files containing secrets, tokens or private SSH details.
- Use **1440×900** for desktop scenes and **764×900** for the mobile scene.
- Record at 1080p or better, 30 fps; add narration in post-production.
- Keep the raw recording out of git; host it externally and link the URL.

## Scene checklist

- [ ] **Intro:** name the project and say it is a live OpenSky-backed map with a read API and
      scheduled data/ML jobs.
- [ ] **Map overview:** show the live map, altitude colours, header stats and Events feed.
- [ ] **Aircraft card:** click a plane; show callsign, type/registration/airline, altitude, speed,
      vertical rate, selected trail and destination estimate.
- [ ] **Hover:** move over another aircraft; show the accent hover and pointer.
- [ ] **Destination caveat:** say the destination is a callsign-route estimate, not certainty; if
      there is no prediction, show the placeholder instead of inventing one.
- [ ] **Events paging:** scroll or click “Load older events”; show that older events load.
- [ ] **Fly-to:** click a geolocated event; show the map moving to it.
- [ ] **Mobile:** resize to under 900 px; show the bottom sheet and collapse it for a fly-to.
- [ ] **Architecture:** show the README system-context diagram; mention collector → ingest →
      TimescaleDB → public-api → React, plus Dagster, stream-worker and Tailscale.
- [ ] **Honest limits:** 90-second sampling, estimates are not safety-of-flight data, the public
      URL is still behind the Cloudflare/security gate.
- [ ] **ML status:** say destination route lookup is live; ETA is still data/baseline work and the
      model is not served until it beats B1 on the final hold-out.
- [ ] **Close:** one sentence about turning noisy positions into a useful live product.

## Recording rules

- Show the product first, architecture second.
- Keep each scene short; cut dead time.
- Do not show API keys, `.env` files, passwords, private hostnames or personal data.
- Do not quote provisional ML numbers as final results.
- Keep the OpenSky/CARTO/OSM attribution visible.
- If live data is missing, use the fixture stack or narrate the expected state; never fake live data.

## Post-production

- [ ] 1080p, 30 fps.
- [ ] Captions or a transcript.
- [ ] No secrets or personal data.
- [ ] Provisional ML numbers labelled provisional.
- [ ] OpenSky and basemap attribution visible.
- [ ] Final video URL added to the README Demo section.
- [ ] M6.1 marked ✅ only after the video is recorded and hosted.

## Fallback

If live data is unavailable:

```bash
bash infra/dev.sh up
cd web
VITE_API_PROXY_TARGET=http://localhost:8001 pnpm dev
```

If a scene still cannot be shown, use a still screenshot and state what is expected. Do not present
a fabricated live map or invented result.
