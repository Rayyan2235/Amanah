"""Make .env from .env.example, so only the keys are left to paste.

Run from the repo root: uv run python -m scripts.setup_env
It fills in the two values that are only random text, and never changes a value already set or
shows one.
"""

import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
RANDOM = ("ADMIN_TOKEN", "SENDER_HASH_SALT")


def fill(text: str) -> str:
    """The same lines, with random text after each empty RANDOM name."""
    for name in RANDOM:
        text = re.sub(
            rf"^{name}=[ \t]*$", f"{name}={secrets.token_urlsafe(36)}", text, flags=re.MULTILINE
        )
    return text


def empty_names(text: str) -> list[str]:
    return re.findall(r"^([A-Z_]+)=[ \t]*$", text, flags=re.MULTILINE)


def main(env: Path = ROOT / ".env") -> int:
    before = env.read_text(encoding="utf-8") if env.is_file() else ""
    after = fill(before or EXAMPLE.read_text(encoding="utf-8"))
    if after != before:
        env.write_text(after, encoding="utf-8", newline="\n")
    sys.stdout.write(f"{env} is ready. Still empty: {', '.join(empty_names(after)) or 'none'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
