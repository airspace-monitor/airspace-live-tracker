"""SQL AST guardrails for text-to-SQL chat (docs/07-llm.md#guardrails).

Enforces every rule in `docs/07-llm.md` using `sqlglot` (PostgreSQL dialect):
- exactly one statement, and it must be a `SELECT` (CTEs allowed);
- no `INTO`, no locking clauses (`FOR UPDATE`, etc.), no DDL/DML/COPY/SET;
- every table/relation (excluding CTE aliases) must be one of the six `llm.v_*` views;
- every SQL function call must be on the explicit allow-list (blocking `pg_sleep`, `set_config`,
  `dblink`, `pg_read_file`, etc.);
- wrapped in `SELECT * FROM (<query>) AS q LIMIT <max_rows>`.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

ALLOWED_VIEWS: frozenset[str] = frozenset(
    {
        "v_live_aircraft",
        "v_flights",
        "v_traffic_hourly",
        "v_events",
        "v_arrivals",
        "v_weather",
    }
)

ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "round",
        "abs",
        "ceil",
        "ceiling",
        "floor",
        "coalesce",
        "nullif",
        "greatest",
        "least",
        "lower",
        "upper",
        "length",
        "trim",
        "concat",
        "date_trunc",
        "date_part",
        "extract",
        "now",
        "current_timestamp",
        "to_char",
        "percentile_cont",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
    }
)

# Typed sqlglot `exp.Func` subclasses corresponding to the allow-listed functions or SQL syntax.
_ALLOWED_FUNC_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Abs,
    exp.Avg,
    exp.Case,
    exp.Cast,
    exp.Ceil,
    exp.Coalesce,
    exp.Concat,
    exp.Count,
    exp.CurrentTimestamp,
    exp.DateTrunc,
    exp.DenseRank,
    exp.Extract,
    exp.Floor,
    exp.Greatest,
    exp.If,
    exp.Lag,
    exp.Lead,
    exp.Least,
    exp.Length,
    exp.Lower,
    exp.Max,
    exp.Min,
    exp.Nullif,
    exp.PercentileCont,
    exp.Rank,
    exp.Round,
    exp.RowNumber,
    exp.Sum,
    exp.TimestampTrunc,
    exp.TimeToStr,
    exp.Trim,
    exp.Upper,
)

# Forbidden node types anywhere inside the AST (e.g. inside CTEs or subqueries).
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Into,
    exp.Lock,
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Set,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Grant,
    exp.Revoke,
)


class SqlGuardError(ValueError):
    """Raised when a generated SQL query violates the chat guardrails."""


def validate_sql(raw_sql: str) -> str:
    """Validate `raw_sql` and return a normalized single PostgreSQL SELECT statement."""
    cleaned = raw_sql.strip().rstrip(";").strip()
    if not cleaned:
        raise SqlGuardError("SQL query is empty")

    try:
        statements = sqlglot.parse(cleaned, read="postgres")
    except ParseError as exc:
        raise SqlGuardError(f"SQL syntax error: {exc}") from exc

    statements = [stmt for stmt in statements if stmt is not None]
    if len(statements) != 1:
        raise SqlGuardError("Only a single SELECT statement is allowed")

    tree = statements[0]
    if not isinstance(tree, exp.Select):
        raise SqlGuardError("Only SELECT statements (with optional CTEs) are allowed")

    for forbidden in _FORBIDDEN_NODES:
        if tree.find(forbidden) is not None:
            raise SqlGuardError(f"Forbidden SQL clause: {forbidden.__name__}")

    if tree.args.get("locks"):
        raise SqlGuardError("Locking clauses (FOR UPDATE / FOR SHARE) are not allowed")

    # Collect CTE names so references to CTEs are not rejected as non-llm tables.
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE) if cte.alias_or_name}

    tables = list(tree.find_all(exp.Table))
    real_views = 0
    for table in tables:
        if table.catalog:
            raise SqlGuardError(f"Catalog-qualified tables are not allowed: {table.sql()}")
        schema = (table.db or "").lower()
        name = (table.name or "").lower()
        if not schema and name in cte_names:
            continue
        if schema != "llm" or name not in ALLOWED_VIEWS:
            qualified = f"{schema}.{name}" if schema else name
            raise SqlGuardError(
                f"Relation '{qualified}' is not allowed; only llm.v_* curated views may be queried"
            )
        real_views += 1

    if real_views == 0:
        raise SqlGuardError("Query must select from at least one llm.v_* view")

    for func in tree.find_all(exp.Func):
        if isinstance(func, exp.Connector):
            # Boolean operators (AND / OR) subclass exp.Func in sqlglot 30+.
            continue
        if isinstance(func, exp.Anonymous):
            fn_name = func.name.lower()
            if fn_name not in ALLOWED_FUNCTIONS:
                raise SqlGuardError(f"Function '{fn_name}' is not on the allow-list")
        elif isinstance(func, _ALLOWED_FUNC_TYPES):
            continue
        else:
            fn_name = func.sql_name().lower()
            if fn_name not in ALLOWED_FUNCTIONS:
                raise SqlGuardError(f"Function '{fn_name}' is not on the allow-list")

    return cleaned


def wrap_limit(validated_sql: str, *, max_rows: int = 200) -> str:
    """Wrap a validated SELECT query in an outer row cap (docs/07-llm.md)."""
    if max_rows <= 0:
        raise ValueError("max_rows must be positive")
    return f"SELECT * FROM ({validated_sql}) AS q LIMIT {max_rows}"
