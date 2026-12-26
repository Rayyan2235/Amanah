"""Claude Code PostToolUse hook: lint a Python file the moment an agent edits it.

Exit code 2 hands ruff's message back to the agent, so it fixes the mistake in seconds
instead of at commit. The same rules run again in the pre commit gate and in CI.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKS = (
    ("ruff", "check", "--ignore-noqa", "--quiet"),
    ("ruff", "format", "--check", "--quiet"),
)


def changed_file(event: str) -> Path | None:
    raw = json.loads(event or "{}").get("tool_input", {}).get("file_path", "")
    path = Path(raw).resolve() if raw else None
    if path is None or path.suffix != ".py" or not path.is_file():
        return None
    return path if path.is_relative_to(ROOT) else None


def lint(path: Path) -> str:
    failures = []
    for check in CHECKS:
        run = subprocess.run(
            [sys.executable, "-m", *check, str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != 0:
            failures.append((run.stdout + run.stderr).strip() or f"{check[1]} failed on {path}")
            if check[1] == "format":
                failures.append(f"Run: uv run ruff format {path}")
    return "\n".join(failures)


def main() -> int:
    path = changed_file(sys.stdin.read())
    if path is None:
        return 0
    problems = lint(path)
    if not problems:
        return 0
    sys.stderr.write(problems + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
