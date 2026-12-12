"""T1.7: CLIP vectors for the real entries (planner A section 9, tests 1 to 8)."""

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.checks import image as c1
from app.checks.clip import Vector
from app.registry.loader import DATA_DIR
from app.registry.models import CLIP_DIMENSIONS, RegistryEntry
from app.shared.config import CLIP_MODEL_SHA256
from app.shared.http import FetchError, FetchResult
from scripts import seed_clip_vecs as script

URL = "https://images.example.org/photo.jpg"
VECTOR = np.random.default_rng(7).normal(size=CLIP_DIMENSIONS).astype(np.float32)
VECTOR /= np.linalg.norm(VECTOR)


def photo(seed: int) -> Image.Image:
    pixels = np.random.default_rng(seed).integers(0, 255, (240, 320, 3), dtype=np.uint8)
    return Image.fromarray(pixels)


def png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def embed(img: Image.Image) -> Vector:
    return VECTOR


class FakeHttp:
    def __init__(self, status: int = 200, body: bytes = b"", error: bool = False) -> None:
        self.status, self.body, self.error = status, body, error
        self.urls: list[str] = []

    async def fetch_public(self, url: str) -> FetchResult:
        self.urls.append(url)
        if self.error:
            raise FetchError("connection reset")
        return FetchResult(status=self.status, url=url, hops=(url,), body=self.body)


def write_entry(data_dir: Path, entry_id: str = "lg-real-photo") -> Path:
    data_dir.mkdir(exist_ok=True)
    entry = {
        "id": entry_id,
        "name": "A real campaign",
        "cause": "gaza",
        "story_text": "Families need blankets this winter.",
        "official_url": "https://www.launchgood.com/v4/campaign/example_campaign",
        "payees": ["https://www.launchgood.com/v4/campaign/example_campaign"],
        "verified_by": "It is a LaunchGood campaign that LaunchGood screens.",
        "verified_source_url": "https://www.launchgood.com/v4/campaign/example_campaign",
        "images": [{"source_url": URL, "phashes": c1.hash_registry_photo(c1.prepare(photo(1)))}],
        "sample": False,
    }
    path = data_dir / f"{entry_id}.json"
    path.write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


async def run(data_dir: Path, http: FakeHttp, force: bool = False) -> list[tuple[str, str]]:
    return await script.seed(data_dir, http, embed, force=force)


@pytest.mark.anyio
async def test_a_matching_photo_gets_its_vector_rounded_and_the_file_still_loads(
    tmp_path: Path,
) -> None:
    path = write_entry(tmp_path)
    before = path.read_text(encoding="utf-8")

    report = await run(tmp_path, FakeHttp(body=png(photo(1))))

    after = path.read_text(encoding="utf-8")
    vec = RegistryEntry.model_validate_json(after).images[0].clip_vec
    assert report == [("lg-real-photo", "ok")]
    assert vec is not None and len(vec) == CLIP_DIMENSIONS
    assert vec == tuple(round(float(v), 6) for v in VECTOR)
    assert len(after.splitlines()) == len(before.splitlines()) + 1, "one line per vector"
    unchanged = json.loads(after)
    del unchanged["images"][0]["clip_vec"]
    assert unchanged == json.loads(before)


@pytest.mark.anyio
async def test_a_changed_photo_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_entry(tmp_path)
    before = path.read_text(encoding="utf-8")

    report = await run(tmp_path, FakeHttp(body=png(photo(2))))

    assert report == [("lg-real-photo", "skipped: changed")]
    assert path.read_text(encoding="utf-8") == before
    assert "lg-real-photo" in capsys.readouterr().out


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("http", "status"),
    [
        (FakeHttp(error=True), "skipped: fetch"),
        (FakeHttp(status=404), "skipped: fetch"),
        (FakeHttp(status=403), "skipped: refused"),
        (FakeHttp(status=429), "skipped: refused"),
        (FakeHttp(body=b"<!DOCTYPE html><title>Just a moment...</title>"), "skipped: refused"),
        (FakeHttp(body=b"not an image at all"), "skipped: unreadable"),
    ],
)
async def test_a_failed_fetch_skips_with_one_request(
    tmp_path: Path, http: FakeHttp, status: str
) -> None:
    path = write_entry(tmp_path)
    before = path.read_text(encoding="utf-8")

    assert await run(tmp_path, http) == [("lg-real-photo", status)]
    assert path.read_text(encoding="utf-8") == before
    assert http.urls == [URL], "one request per image, no retry"


@pytest.mark.anyio
async def test_an_image_over_the_pixel_cap_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_entry(tmp_path)
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(c1, "MAX_PIXELS", 1000)

    assert await run(tmp_path, FakeHttp(body=png(photo(1)))) == [
        ("lg-real-photo", "skipped: unreadable")
    ]
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.anyio
async def test_a_second_run_changes_nothing_and_force_rewrites(tmp_path: Path) -> None:
    path = write_entry(tmp_path)
    await run(tmp_path, FakeHttp(body=png(photo(1))))
    first = path.read_text(encoding="utf-8")

    again = FakeHttp(body=png(photo(1)))
    assert await run(tmp_path, again) == [("lg-real-photo", "ok: already had one")]
    assert again.urls == []
    assert path.read_text(encoding="utf-8") == first

    forced = FakeHttp(body=png(photo(1)))
    path.write_text(first.replace(str(round(float(VECTOR[0]), 6)), "0.0", 1), encoding="utf-8")
    assert await run(tmp_path, forced, force=True) == [("lg-real-photo", "ok")]
    assert forced.urls == [URL]
    assert path.read_text(encoding="utf-8") == first


@pytest.mark.anyio
async def test_demo_entries_are_left_alone(tmp_path: Path) -> None:
    path = write_entry(tmp_path, "demo-real-photo")
    before = path.read_text(encoding="utf-8")
    http = FakeHttp(body=png(photo(1)))

    assert await run(tmp_path, http) == []
    assert http.urls == []
    assert path.read_text(encoding="utf-8") == before


def test_a_missing_model_stops_with_an_error_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_entry(tmp_path)
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(script, "DATA_DIR", tmp_path)
    monkeypatch.setattr(script, "load_embedder", lambda model_path: None)

    assert script.main([]) == 1
    assert "No CLIP model" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.anyio
async def test_only_the_entry_files_are_written_and_never_the_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    path = write_entry(data_dir)
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    body = png(photo(1))
    saved: list[object] = []
    monkeypatch.setattr(Image.Image, "save", lambda *args, **kwargs: saved.append(args))

    await run(data_dir, FakeHttp(body=body))

    assert saved == []
    assert sorted(p for p in tmp_path.rglob("*") if p.is_file()) == [path]
    assert body not in path.read_bytes()


def test_the_vectors_were_made_with_the_pinned_model() -> None:
    assert script.VECTORS_MODEL_SHA256 == CLIP_MODEL_SHA256


def test_every_real_photo_has_a_vector_or_a_reason() -> None:
    missing = []
    for path in sorted(DATA_DIR.glob("*.json")):
        entry = RegistryEntry.model_validate_json(path.read_text(encoding="utf-8"))
        if entry.id.startswith("demo-"):
            continue
        if any(image.clip_vec is None for image in entry.images) and entry.id not in script.SKIPPED:
            missing.append(entry.id)
    assert missing == []
    assert all(reason.startswith("skipped: ") for reason in script.SKIPPED.values())
