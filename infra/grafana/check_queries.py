"""Checks the panel queries of the given dashboards.

Default: prints every SQL panel query as plain SQL, with Grafana's time macro replaced, for
infra/test-db.sh to run as grafana_reader. A query that fails there would fail in Grafana too
(missing grant, renamed column, syntax error).

--promql: prints every PromQL panel query as a Prometheus rules file instead, with Grafana's
interval variables replaced, so `promtool check rules` catches syntax errors and unknown functions.
"""

import json
import re
import sys

MACRO = re.compile(r"\$__timeFilter\(([^)]+)\)")
PROM_VARS = {"$__rate_interval": "2m", "$__interval": "1m", "$__range": "1h"}


def panels(dashboard: dict) -> list[dict]:
    """Top-level panels, and those inside collapsed rows."""
    out = []
    for panel in dashboard["panels"]:
        out.append(panel)
        out.extend(panel.get("panels", []))
    return out


def sql_targets(path: str) -> None:
    with open(path, encoding="utf-8") as f:
        dashboard = json.load(f)
    for panel in panels(dashboard):
        for target in panel.get("targets", []):
            if "rawSql" not in target:
                continue
            sql = MACRO.sub(r"\1 > now() - interval '2 days'", target["rawSql"])
            if "$" in sql:
                sys.exit(f"{path}: unhandled macro in panel {panel['title']!r}: {sql}")
            print(f"\\echo {panel['title']}")
            print(f"{sql};")


def promql_rules(paths: list[str]) -> None:
    print("groups:")
    for path in paths:
        with open(path, encoding="utf-8") as f:
            dashboard = json.load(f)
        exprs = [
            (p["title"], t["expr"])
            for p in panels(dashboard)
            for t in p.get("targets", [])
            if "expr" in t
        ]
        if not exprs:
            continue
        print(f"  - name: {json.dumps(dashboard['uid'])}")
        print("    rules:")
        for i, (title, expr) in enumerate(exprs):
            for var, value in PROM_VARS.items():
                expr = expr.replace(var, value)
            if "$" in expr:
                sys.exit(f"{path}: unhandled variable in panel {title!r}: {expr}")
            print(f"      - record: dashboard:{dashboard['uid'].replace('-', '_')}:{i}")
            print(f"        expr: {json.dumps(expr)}")


def main(args: list[str]) -> None:
    if args and args[0] == "--promql":
        promql_rules(args[1:])
    else:
        for path in args:
            sql_targets(path)


if __name__ == "__main__":
    main(sys.argv[1:])
