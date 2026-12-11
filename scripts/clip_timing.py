"""T1.4 timing test (planner A section 5): load time and time per image for the pinned model.

Run from the repo root: uv run python -m scripts.clip_timing
Run it on the deploy machine too; numbers from a laptop do not stand in for Replit.
"""

import statistics
import sys
import time
from pathlib import Path

from PIL import Image

from app.checks.clip import load_embedder
from app.shared.config import CLIP_MODEL_PATH

IMAGES = sorted(Path("eval/test_set/images").rglob("*.jpg"))
ROUNDS = 3


def main() -> None:
    start = time.perf_counter()
    embed = load_embedder(CLIP_MODEL_PATH)
    load_s = time.perf_counter() - start
    if embed is None:
        raise SystemExit("CLIP model missing: run uv run python -m scripts.fetch_clip_model")
    photos = [Image.open(path).convert("RGB") for path in IMAGES]
    embed(photos[0])
    times: list[float] = []
    for _ in range(ROUNDS):
        for photo in photos:
            start = time.perf_counter()
            embed(photo)
            times.append(time.perf_counter() - start)
    p95 = statistics.quantiles(times, n=20)[-1]
    sys.stdout.write(f"model load {load_s:.2f} s; {len(photos)} images x {ROUNDS}\n")
    sys.stdout.write(
        f"per image: median {statistics.median(times) * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms"
        + "\n"
    )


if __name__ == "__main__":
    main()
