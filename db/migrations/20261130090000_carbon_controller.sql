-- migrate:up
-- MK.6 (docs/adr/0006-carbon-aware-operations.md#data-and-interfaces). Written by the
-- carbon-controller, which connects as `jobs`.

-- One row per change: the mode (eco while the signal has been dirty for 10 min) and the
-- public-api replica cap applied with it. reason: 'signal' for a mode change, 'slo_guardrail'
-- when the cap is lifted in eco mode because the live map got slow, 'startup' on a restart.
CREATE TABLE ops.carbon_mode (
  since             timestamptz PRIMARY KEY,
  mode              text NOT NULL CHECK (mode IN ('normal', 'eco')),
  reason            text NOT NULL CHECK (reason IN ('signal', 'slo_guardrail', 'startup')),
  intensity_g_kwh   real,
  max_replicas      smallint NOT NULL CHECK (max_replicas >= 1)
);

-- The controller's SLO probes every 30 s (ADR-0006 §3).
CREATE TABLE ops.slo_probes (
  ts     timestamptz NOT NULL,
  slo    text NOT NULL CHECK (slo IN ('ingest_available', 'live_fresh', 'live_fast')),
  ok     boolean NOT NULL,
  value  real,                         -- latency in ms, or the snapshot age in s for live_fresh
  PRIMARY KEY (slo, ts)
);
CREATE INDEX ON ops.slo_probes (ts DESC);

-- Estimated energy of each service every 5 min: pod CPU (metrics-server) × W per core.
CREATE TABLE ops.service_energy (
  ts               timestamptz NOT NULL,
  service          text NOT NULL,
  cpu_cores        real NOT NULL,
  energy_kwh       double precision NOT NULL,
  intensity_g_kwh  real,
  gco2e            double precision,
  PRIMARY KEY (service, ts)
);

GRANT SELECT, INSERT ON ops.carbon_mode, ops.slo_probes, ops.service_energy TO jobs;
GRANT SELECT ON ops.carbon_mode, ops.slo_probes, ops.service_energy TO grafana_reader, app_reader;

-- migrate:down
