"""Decision ids, plan sections and task ids pointed at notes outside the repo, which no agent
can open. Write the reason itself instead."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = {".py", ".html", ".css", ".js", ".sql", ".md", ".json", ".toml", ".yml", ".yaml", ".txt"}
SKIPPED = {".git", ".venv", ".verify", "models", "node_modules", "__pycache__", ".ruff_cache"}
NAMED = {".replit", ".gitignore", ".importlinter", ".env.example"}
POINTER = re.compile(
    r"\bE\d{2}\b"
    r"|\b[Pp]lan(?: section)? \d+(?:\.\d+)*"
    r"|\b[Pp]lanner [AB]\b"
    r"|\bT\d+\.\d+\b"
)


def scanned() -> list[Path]:
    return [
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and not SKIPPED.intersection(path.relative_to(ROOT).parts)
        and (path.suffix in TEXT or path.name in NAMED)
        and path.name != "uv.lock"
        and path != Path(__file__).resolve()
    ]


def pointers(text: str) -> list[str]:
    return [match.group(0) for match in POINTER.finditer(text)]


def test_no_file_points_at_notes_outside_the_repo() -> None:
    found = [
        f"{path.relative_to(ROOT)}: {pointer}"
        for path in scanned()
        for pointer in pointers(path.read_text(encoding="utf-8", errors="replace"))
    ]

    assert found == [], "Write the reason instead of the id:\n" + "\n".join(found)


def test_the_check_finds_each_kind_of_pointer() -> None:
    text = "fail closed (E30); plan section 8.3; Plan 9.5: wait; planner A says; T5.13 built"

    assert pointers(text) == ["E30", "plan section 8.3", "Plan 9.5", "planner A", "T5.13"]


def test_ordinary_text_is_not_a_pointer() -> None:
    text = "E501 is a ruff rule; a plan to give; Python 3.12; section of the page; 2E30"

    assert pointers(text) == []
