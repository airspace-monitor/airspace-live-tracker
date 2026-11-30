-- migrate:up
-- MK.5: requests the service served in the 5 minutes (public-api and ingest-api count them;
-- health checks excluded), for gCO2e per request = gco2e / requests. NULL when unknown.
ALTER TABLE ops.service_energy ADD COLUMN requests integer CHECK (requests >= 0);

-- migrate:down
