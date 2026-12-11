"""Download the pinned CLIP image model once, at build time (T1.4, planner A section 5).

Run from the repo root: uv run python -m scripts.fetch_clip_model
The file is checked against its SHA-256 before it is moved into place, and never committed.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

from app.shared.config import (
    CLIP_MODEL_FILE,
    CLIP_MODEL_PATH,
    CLIP_MODEL_REPO,
    CLIP_MODEL_REVISION,
    CLIP_MODEL_SHA256,
)

URL = f"https://huggingface.co/{CLIP_MODEL_REPO}/resolve/{CLIP_MODEL_REVISION}/{CLIP_MODEL_FILE}"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    if CLIP_MODEL_PATH.is_file() and sha256(CLIP_MODEL_PATH) == CLIP_MODEL_SHA256:
        sys.stdout.write(f"CLIP model already in place at {CLIP_MODEL_PATH}\n")
        return 0
    CLIP_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    partial = CLIP_MODEL_PATH.with_suffix(".part")
    urllib.request.urlretrieve(URL, partial)
    if sha256(partial) != CLIP_MODEL_SHA256:
        partial.unlink()
        sys.stderr.write(f"CLIP model from {URL} has the wrong SHA-256; nothing was kept.\n")
        return 1
    partial.replace(CLIP_MODEL_PATH)
    sys.stdout.write(f"CLIP model saved to {CLIP_MODEL_PATH}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
