"""The committed fixture database matches its generator (db/seeds/fixture, M1.17)."""

import subprocess
import sys
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixture"


def test_fixture_sql_is_up_to_date(tmp_path: Path) -> None:
    out = tmp_path / "fixture.sql"
    subprocess.run([sys.executable, str(FIXTURE / "generate.py"), str(out)], check=True)
    committed = (FIXTURE / "fixture.sql").read_bytes().replace(b"\r\n", b"\n")
    assert out.read_bytes() == committed, "run: uv run python db/seeds/fixture/generate.py"


def test_fixture_has_no_real_identifiers() -> None:
    sql = (FIXTURE / "fixture.sql").read_text(encoding="utf-8")
    assert "fixture-01" in sql
    # Every aircraft is in the fa0000-faffff block, which this repo uses only for fixtures.
    assert "'fa00" in sql and "pi-daniel" not in sql
