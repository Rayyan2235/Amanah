import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "lint_changed.py"


@pytest.fixture
def folder() -> Iterator[Path]:
    """Inside the repo, so ruff reads pyproject.toml; .verify/ is ignored by git."""
    path = ROOT / ".verify" / "lint-hook-test"
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def edited(path: Path) -> subprocess.CompletedProcess[str]:
    event = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(path)}})
    return subprocess.run(
        [sys.executable, str(HOOK)], input=event, capture_output=True, text=True, check=False
    )


def test_a_banned_import_is_sent_back_to_the_agent(folder: Path) -> None:
    path = folder / "bad.py"
    path.write_text("import requests\n\nrequests.get\n", encoding="utf-8")

    run = edited(path)

    assert run.returncode == 2
    assert "Use app.shared.http" in run.stderr


def test_unformatted_code_is_sent_back_with_the_fix(folder: Path) -> None:
    path = folder / "messy.py"
    path.write_text("x=1\n", encoding="utf-8")

    run = edited(path)

    assert run.returncode == 2
    assert f"Run: uv run ruff format {path}" in run.stderr


def test_clean_code_passes_quietly(folder: Path) -> None:
    path = folder / "good.py"
    path.write_text("x = 1\n", encoding="utf-8")

    run = edited(path)

    assert (run.returncode, run.stderr) == (0, "")


def test_files_that_are_not_python_are_left_alone(folder: Path) -> None:
    path = folder / "notes.txt"
    path.write_text("import requests\n", encoding="utf-8")

    assert edited(path).returncode == 0


def test_the_project_settings_run_the_hook_after_every_edit() -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PostToolUse"]

    assert set(entry["matcher"].split("|")) >= {"Edit", "Write"}
    assert "lint_changed.py" in entry["hooks"][0]["command"]
