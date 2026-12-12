"""Give the real registry entries' photos a CLIP vector (T1.7, planner A section 9, E62).

Run by hand on a developer machine, never at app start and never in CI:
    uv run python -m scripts.seed_clip_vecs [--force]

Each real photo is fetched once from its source_url, checked against its stored pHash, embedded
with the pinned model and dropped. Only the vector is written; the photo never leaves memory (E20).
"""

import argparse
import asyncio
import io
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import imagehash
from PIL import Image, UnidentifiedImageError

from app.checks import image as c1
from app.checks.clip import Embedder, load_embedder
from app.registry.loader import DATA_DIR
from app.registry.models import CLIP_DECIMALS, RegistryEntry, RegistryImage
from app.shared.config import CLIP_MODEL_PATH
from app.shared.http import FetchError, HttpClient, PublicHttp

# The model the committed vectors were made with. A test holds it to CLIP_MODEL_SHA256, so a new
# model fails the gate until this script runs again with --force.
VECTORS_MODEL_SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"
# Real entries the last run could not give a vector, with the reason. They match by pHash only.
SKIPPED: dict[str, str] = {}

FETCH_MAX_BYTES = 8 * 1024 * 1024
FETCH_TIMEOUT_S = 20.0
REFUSALS = {401, 403, 429}


def _looks_like_a_page(body: bytes) -> bool:
    """A bot check or sign in page in place of the photo."""
    return body.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html"))


async def vector_for(
    entry_id: str, image: RegistryImage, http: HttpClient, embed: Embedder
) -> tuple[str, list[float] | None]:
    """One request, no retry. Any refusal is final (E62)."""
    try:
        result = await http.fetch_public(str(image.source_url))
    except FetchError:
        return "skipped: fetch", None
    if result.status in REFUSALS or (result.status == 200 and _looks_like_a_page(result.body)):
        return "skipped: refused", None
    if result.status != 200:
        return "skipped: fetch", None
    try:
        with Image.open(io.BytesIO(result.body)) as img:
            if img.width * img.height > c1.MAX_PIXELS:
                return "skipped: unreadable", None
            img.draft("RGB", c1.JPEG_DRAFT)
            prepared = c1.prepare(img)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        return "skipped: unreadable", None
    stored = image.phashes.get("full")
    fetched = imagehash.hex_to_hash(c1.hash_registry_photo(prepared)["full"])
    distance = None if stored is None else fetched - imagehash.hex_to_hash(stored)
    if distance is None or distance > c1.STRONG_MAX:
        sys.stdout.write(f"{entry_id}: the photo at its source_url changed (distance {distance})\n")
        return "skipped: changed", None
    return "ok", [round(float(value), CLIP_DECIMALS) for value in embed(prepared)]


def _with_vectors(text: str, vectors: dict[int, list[float]]) -> str:
    """The file with the new vectors, keeping key order and two-space indent.

    Each clip_vec sits on one line, so a vector adds one line to the diff, not 512.
    """
    data = json.loads(text)
    every = {i: image["clip_vec"] for i, image in enumerate(data["images"]) if "clip_vec" in image}
    every.update(vectors)
    for index in every:
        data["images"][index]["clip_vec"] = f"__clip_vec_{index}__"
    out = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    for index, vector in every.items():
        out = out.replace(f'"__clip_vec_{index}__"', json.dumps(vector))
    RegistryEntry.model_validate_json(out)
    return out


async def seed(
    data_dir: Path, http: HttpClient, embed: Embedder, force: bool = False
) -> list[tuple[str, str]]:
    """One (entry id, status) per real entry. Writes only the JSON files in data_dir."""
    report: list[tuple[str, str]] = []
    for path in sorted(data_dir.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        entry = RegistryEntry.model_validate_json(text)
        if entry.id.startswith("demo-"):
            continue
        vectors: dict[int, list[float]] = {}
        statuses: list[str] = []
        for index, image in enumerate(entry.images):
            if image.source_url is None or (image.clip_vec is not None and not force):
                continue
            status, vector = await vector_for(entry.id, image, http, embed)
            statuses.append(status)
            if vector is not None:
                vectors[index] = vector
        if vectors:
            path.write_text(_with_vectors(text, vectors), encoding="utf-8", newline="\n")
        skips = [status for status in statuses if status != "ok"]
        report.append(
            (entry.id, skips[0] if skips else "ok" if statuses else "ok: already had one")
        )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="re-embed images that have a vector")
    args = parser.parse_args(argv)
    embed = load_embedder(CLIP_MODEL_PATH)
    if embed is None:
        sys.stderr.write("No CLIP model: run uv run python -m scripts.fetch_clip_model first.\n")
        return 1
    http = PublicHttp(timeout_s=FETCH_TIMEOUT_S, max_bytes=FETCH_MAX_BYTES)
    report = asyncio.run(seed(DATA_DIR, http, embed, force=args.force))
    for entry_id, status in report:
        sys.stdout.write(f"{entry_id}: {status}\n")
    done = sum(status.startswith("ok") for _, status in report)
    sys.stdout.write(f"{done} of {len(report)} real entries have CLIP vectors\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
