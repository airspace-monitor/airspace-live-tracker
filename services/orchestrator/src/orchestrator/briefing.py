"""`llm_briefing` (docs/04-pipelines.md#p4--orchestrated-jobs, docs/07-llm.md#1--airspace-briefing).

Every 30 minutes at :01 and :31 UTC:
1. Extracts grounded airspace facts for the 30-minute window that just ended.
2. Calls the configured OpenAI-compatible LLM (default: Groq free tier) with `briefing_v1`.
3. Runs the deterministic number check (`pass` / `fail`).
4. Upserts the briefing into `llm.briefings` keyed by `window_end` (idempotent).

When `LLM_API_KEY` is unset, the job logs and exits cleanly without writing a row.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from dagster import (
    Config,
    DefaultScheduleStatus,
    OpExecutionContext,
    RunRequest,
    ScheduleEvaluationContext,
    job,
    op,
    schedule,
)
from psycopg.types.json import Jsonb

from airspace_common.settings import JobsSettings
from llm.briefing import BriefingDraft, extract_facts, generate_briefing
from llm.client import LLMClient, OpenAICompatClient
from orchestrator.job_runs import recorded_run

STEP = timedelta(minutes=30)

UPSERT_BRIEFING_SQL = """
INSERT INTO llm.briefings
  (generated_at, window_start, window_end, model, prompt_version, facts, content_md,
   number_check, input_tokens, output_tokens)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (window_end) DO UPDATE SET
  generated_at = excluded.generated_at,
  window_start = excluded.window_start,
  model = excluded.model,
  prompt_version = excluded.prompt_version,
  facts = excluded.facts,
  content_md = excluded.content_md,
  number_check = excluded.number_check,
  input_tokens = excluded.input_tokens,
  output_tokens = excluded.output_tokens
"""


def window_for_tick(tick: datetime) -> tuple[datetime, datetime]:
    """The 30-minute UTC window that just ended before `tick`."""
    utc = tick.astimezone(UTC)
    floored = utc.replace(minute=(utc.minute // 30) * 30, second=0, microsecond=0)
    return floored - STEP, floored


def run_briefing(
    conn: psycopg.Connection[Any],
    client: LLMClient,
    *,
    window_start: datetime,
    window_end: datetime,
    model: str,
) -> BriefingDraft:
    """Extract facts, generate a briefing, run the number check, and upsert into `llm.briefings`."""
    facts = extract_facts(conn, window_start, window_end)
    draft = generate_briefing(client, facts=facts, model=model)
    conn.execute(
        UPSERT_BRIEFING_SQL,
        (
            datetime.now(UTC),
            window_start.astimezone(UTC),
            window_end.astimezone(UTC),
            draft.model,
            draft.prompt_version,
            Jsonb(facts),
            draft.content_md,
            draft.number_check,
            draft.input_tokens,
            draft.output_tokens,
        ),
    )
    return draft


class BriefingWindow(Config):
    """The scheduled tick or explicit `[window_start, window_end)` (ISO 8601 with UTC offset)."""

    window_end: str
    window_start: str | None = None


@op
def llm_briefing_op(context: OpExecutionContext, config: BriefingWindow) -> None:
    tick = datetime.fromisoformat(config.window_end)
    if config.window_start:
        start = datetime.fromisoformat(config.window_start).astimezone(UTC)
        end = tick.astimezone(UTC)
    else:
        start, end = window_for_tick(tick)

    settings = JobsSettings()
    api_key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    if not api_key:
        context.log.info("LLM_API_KEY is not configured; skipping airspace briefing")
        return

    client = OpenAICompatClient(
        base_url=settings.llm_base_url,
        api_key=api_key,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    with recorded_run(settings, "llm_briefing", start, end) as run:
        draft = run_briefing(
            run.conn,
            client,
            window_start=start,
            window_end=end,
            model=settings.llm_model_briefing,
        )
        run.rows_out = 1
    context.log.info(
        f"briefing stored for {end.isoformat()} ({draft.model}): number_check={draft.number_check}"
        + (f", unmatched={list(draft.unmatched_numbers)}" if draft.unmatched_numbers else "")
    )


@job(description="Generate a grounded 30-minute airspace briefing into llm.briefings.")
def llm_briefing() -> None:
    llm_briefing_op()


@schedule(
    job=llm_briefing,
    cron_schedule="1,31 * * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def llm_briefing_schedule(context: ScheduleEvaluationContext) -> RunRequest:
    tick = (context.scheduled_execution_time or datetime.now(UTC)).astimezone(UTC)
    return RunRequest(
        run_key=tick.isoformat(),
        run_config={"ops": {"llm_briefing_op": {"config": {"window_end": tick.isoformat()}}}},
    )
