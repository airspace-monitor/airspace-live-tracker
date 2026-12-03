"""Evaluation CLI for M5.5 (`docs/07-llm.md#3--evaluation-ci`).

Two modes:
- `--mode offline` (default, runs in CI with no API key):
  1. Verifies every reference SQL in `services/llm/eval/golden.yaml` passes `validate_sql`.
  2. Verifies `check_numbers` passes all 10 valid fixture briefings and rejects all 10
     hallucinated-number drafts in `services/llm/eval/briefing_fixtures.json`.
- `--mode live` (manual / workflow_dispatch with `LLM_API_KEY` and `LLM_READONLY_DATABASE_URL`):
  Runs all golden questions through `answer_question` against the database, compares the executed
  result sets against each question's `reference_sql`, and exits non-zero below `--min-accuracy`
  (default 0.80).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml

from llm.briefing import check_numbers
from llm.chat import QueryResult, answer_question, json_safe, load_views_catalogue
from llm.client import OpenAICompatClient
from llm.sql_guard import validate_sql, wrap_limit

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN = EVAL_DIR / "golden.yaml"
DEFAULT_FIXTURES = EVAL_DIR / "briefing_fixtures.json"


class _PgReadonlyRunner:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def run_readonly(self, wrapped_sql: str) -> QueryResult:
        with psycopg.connect(self._dsn) as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '5s'")
            cur = conn.execute(wrapped_sql)
            cols = tuple(desc.name for desc in (cur.description or ()))
            rows = tuple(tuple(row) for row in cur.fetchall())
        return QueryResult(columns=cols, rows=rows)


def _normalise_rows(rows: list[list[Any]]) -> list[tuple[Any, ...]]:
    normalised: list[tuple[Any, ...]] = []
    for row in rows:
        converted = []
        for cell in row:
            val = json_safe(cell)
            if isinstance(val, float):
                val = round(val, 2)
            converted.append(val)
        normalised.append(tuple(converted))
    return sorted(normalised, key=str)


def run_offline(golden_path: Path, fixtures_path: Path) -> dict[str, Any]:
    golden = yaml.safe_load(golden_path.read_text(encoding="utf-8"))
    questions = golden.get("questions") or []
    sql_errors: list[dict[str, str]] = []
    for item in questions:
        try:
            validate_sql(str(item["reference_sql"]))
        except Exception as exc:
            sql_errors.append({"id": str(item["id"]), "error": str(exc)})

    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    briefing_failures: list[dict[str, Any]] = []
    for item in fixtures:
        ok_good, bad_nums = check_numbers(item["good_draft"], item["facts"])
        if not ok_good:
            briefing_failures.append(
                {"id": item["id"], "case": "good_draft", "unmatched": bad_nums}
            )
        ok_bad, _ = check_numbers(item["bad_draft"], item["facts"])
        if ok_bad:
            briefing_failures.append({"id": item["id"], "case": "bad_draft_not_caught"})

    passed = (
        not sql_errors and not briefing_failures and len(questions) >= 30 and len(fixtures) >= 10
    )
    return {
        "mode": "offline",
        "golden_questions": len(questions),
        "reference_sql_valid": len(questions) - len(sql_errors),
        "sql_errors": sql_errors,
        "briefing_fixtures": len(fixtures),
        "briefing_failures": briefing_failures,
        "passed": passed,
    }


def run_live(
    *,
    golden_path: Path,
    dsn: str,
    base_url: str,
    api_key: str,
    model: str,
    min_accuracy: float,
) -> dict[str, Any]:
    golden = yaml.safe_load(golden_path.read_text(encoding="utf-8"))
    questions = golden.get("questions") or []
    runner = _PgReadonlyRunner(dsn)
    client = OpenAICompatClient(base_url=base_url, api_key=api_key)
    views_doc = load_views_catalogue()

    details: list[dict[str, Any]] = []
    matched = 0
    for item in questions:
        ref_sql = validate_sql(str(item["reference_sql"]))
        try:
            expected = runner.run_readonly(wrap_limit(ref_sql))
        except Exception as exc:
            details.append({"id": item["id"], "passed": False, "error": f"reference_sql: {exc}"})
            continue
        expected_rows = _normalise_rows([list(r) for r in expected.rows])
        try:
            res = answer_question(
                client,
                runner,
                question=str(item["question"]),
                model=model,
                views_doc=views_doc,
            )
            got_rows = _normalise_rows(list(res.rows))
            ok = res.sql is not None and got_rows == expected_rows
            if ok:
                matched += 1
            details.append(
                {
                    "id": item["id"],
                    "passed": ok,
                    "generated_sql": res.sql,
                    "expected_rows": len(expected_rows),
                    "got_rows": len(got_rows),
                    "latency_ms": res.latency_ms,
                }
            )
        except Exception as exc:
            details.append({"id": item["id"], "passed": False, "error": str(exc)})

    accuracy = matched / len(questions) if questions else 0.0
    return {
        "mode": "live",
        "model": model,
        "total": len(questions),
        "matched": matched,
        "execution_accuracy": round(accuracy, 4),
        "min_accuracy": min_accuracy,
        "passed": accuracy >= min_accuracy,
        "details": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--min-accuracy", type=float, default=0.80)
    parser.add_argument("--output", type=Path, help="Optional path to write llm-eval.json")
    args = parser.parse_args()

    if args.mode == "offline":
        report = run_offline(args.golden, args.fixtures)
    else:
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        dsn = os.environ.get("LLM_READONLY_DATABASE_URL", "").strip()
        if not api_key or not dsn:
            raise SystemExit("Live eval requires LLM_API_KEY and LLM_READONLY_DATABASE_URL")
        report = run_live(
            golden_path=args.golden,
            dsn=dsn,
            base_url=os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
            api_key=api_key,
            model=os.environ.get("LLM_MODEL_CHAT", "openai/gpt-oss-120b"),
            min_accuracy=args.min_accuracy,
        )

    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    sys.exit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
