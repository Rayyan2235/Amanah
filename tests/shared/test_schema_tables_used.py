"""A table the app never reads is dead code: the next agent copies it, or fills it for nothing."""

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
SCHEMA = (APP / "shared" / "schema.sql").read_text(encoding="utf-8")
TABLE = re.compile(r"create table if not exists (\w+)")


def tables_read(source: str) -> set[str]:
    reads = re.findall(r"(?<!delete )\b(?:from|join)\s+(\w+)", source, flags=re.IGNORECASE)
    return set(reads)


def test_every_table_in_the_schema_is_read_by_the_app() -> None:
    used = set().union(*(tables_read(p.read_text("utf-8")) for p in APP.rglob("*.py")))

    unused = [name for name in TABLE.findall(SCHEMA) if name not in used]

    assert unused == [], f"Delete these from schema.sql, or read them in app code: {unused}"


def test_the_check_finds_a_table_nothing_reads() -> None:
    schema = SCHEMA + "\ncreate table if not exists left_behind (id int);\n"
    used = set().union(*(tables_read(p.read_text("utf-8")) for p in APP.rglob("*.py")))

    assert "left_behind" in [name for name in TABLE.findall(schema) if name not in used]
