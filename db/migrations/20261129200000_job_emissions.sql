-- migrate:up
-- MK.5 (docs/adr/0006-carbon-aware-operations.md#4-measurement-codecarbon-energy--our-signal).
-- Each job run's estimated energy (CodeCarbon, CPU-load model: the A1 VM has no power counters),
-- the carbon intensity the system saw when it finished (ops.carbon_readings) and their product.
-- nominal_at / nominal_intensity_g_kwh are for runs the carbon-aware sensor defers (MK.6).
-- All nullable: a run whose measurement fails still records its result.
ALTER TABLE ops.job_runs
  ADD COLUMN energy_kwh              double precision CHECK (energy_kwh >= 0),
  ADD COLUMN intensity_g_kwh         real CHECK (intensity_g_kwh > 0),
  ADD COLUMN gco2e                   double precision CHECK (gco2e >= 0),
  ADD COLUMN nominal_at              timestamptz,
  ADD COLUMN nominal_intensity_g_kwh real CHECK (nominal_intensity_g_kwh > 0);

-- migrate:down
