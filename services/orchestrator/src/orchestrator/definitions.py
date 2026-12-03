"""The Dagster code location `airspace`, served by the dagster-code container.

Jobs and schedules from docs/04-pipelines.md#p4--orchestrated-jobs are added here as each
milestone builds them.
"""

from dagster import Definitions

from orchestrator.aggregates import agg_backfill_refresh, agg_backfill_refresh_schedule
from orchestrator.anomalies import anomaly_scoring, anomaly_scoring_schedule
from orchestrator.backup import backup
from orchestrator.baseline import baseline_recompute
from orchestrator.briefing import llm_briefing, llm_briefing_schedule
from orchestrator.carbon import carbon_readings_record, carbon_readings_record_schedule
from orchestrator.carbon_sensor import carbon_deferral_sensor
from orchestrator.destinations import (
    destination_inference,
    destination_inference_schedule,
)
from orchestrator.dq import dq_checks, dq_checks_schedule
from orchestrator.events_rebuild import events_rebuild
from orchestrator.gaps import collector_gap_check, collector_gap_check_schedule
from orchestrator.labels import flight_labels_merge, flight_labels_merge_schedule
from orchestrator.metar import metar_fetch, metar_fetch_schedule
from orchestrator.metar_backfill import metar_backfill
from orchestrator.rebuild import flights_rebuild
from orchestrator.ref_refresh import ref_refresh, ref_refresh_schedule
from orchestrator.routes import routes_refresh
from orchestrator.sessionizer import flights_sessionizer, flights_sessionizer_schedule
from orchestrator.training import train_eta, train_eta_schedule

defs = Definitions(
    jobs=[
        agg_backfill_refresh,
        anomaly_scoring,
        backup,
        baseline_recompute,
        carbon_readings_record,
        collector_gap_check,
        destination_inference,
        dq_checks,
        events_rebuild,
        flight_labels_merge,
        flights_rebuild,
        flights_sessionizer,
        llm_briefing,
        metar_backfill,
        metar_fetch,
        ref_refresh,
        routes_refresh,
        train_eta,
    ],
    sensors=[carbon_deferral_sensor],
    schedules=[
        agg_backfill_refresh_schedule,
        anomaly_scoring_schedule,
        carbon_readings_record_schedule,
        collector_gap_check_schedule,
        destination_inference_schedule,
        dq_checks_schedule,
        flight_labels_merge_schedule,
        flights_sessionizer_schedule,
        llm_briefing_schedule,
        metar_fetch_schedule,
        ref_refresh_schedule,
        train_eta_schedule,
    ],
)
