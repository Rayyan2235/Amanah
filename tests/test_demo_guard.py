"""E64: a demo entry matches by photo only when its invented story matches too.

A demo entry's picture may be a public photograph, so a genuine appeal can carry the same one.
Spec: planner A plan section 10.
"""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from test_pipeline import IM, NI, NM, ST, M, by_check

from app.intake.web import EXAMPLES_DIR
from app.pipeline import Appeal, Channel, CheckResult, PipelineDeps, build_deps, check_appeal
from app.registry.loader import DATA_DIR, Registry, load_registry
from app.registry.models import RegistryEntry, RegistryImage
from app.shared.config import Settings
from app.verdict import VerdictCode
from eval.cases import TEST_SET_DIR
from eval.run_eval import RecordedHttp, recorded_extractor

pytestmark = pytest.mark.anyio

LIVE = load_registry()
WELL_PHOTO = DATA_DIR / "images" / "demo-water-well-1.jpg"
REAL_PHOTO = TEST_SET_DIR / "images" / "registry" / "winter-blankets.jpg"
OTHER_PAYEE = "\nhttps://www.gofundme.com/f/example-appeal"
WATER_APPEAL = (
    "Salaam all. The pump in our grandmother's village broke in the spring and forty families"
    " now buy water from a truck. We are raising 1,900 dollars for a new pump and the pipes."
)


def live_entry(entry_id: str) -> RegistryEntry:
    entry = LIVE.get(entry_id)
    assert entry is not None
    return entry


WELL = live_entry("demo-water-well")
REAL = live_entry("lg-yemen-together-water")


def with_photo_read(registry: Registry, image_dir: Path = DATA_DIR) -> PipelineDeps:
    """The real checks with no network, and the photo's text read as if by the LLM (E30)."""
    deps = build_deps(Settings(), registry, RecordedHttp(), image_dir=image_dir)
    return replace(deps, extract_llm=recorded_extractor(""))


@pytest.fixture(scope="module")
def live_deps() -> PipelineDeps:
    return with_photo_read(LIVE)


async def check(deps: PipelineDeps, tmp_path: Path, text: str, *photos: Path) -> CheckResult:
    """check_appeal deletes the photos it is given, so it gets copies, never the registry's."""
    copies = [shutil.copy(photo, tmp_path / f"appeal-{i}.jpg") for i, photo in enumerate(photos)]
    appeal = Appeal(
        text=text, image_paths=tuple(str(copy) for copy in copies), channel=Channel.EVAL
    )
    return await check_appeal(appeal, deps)


@pytest.mark.parametrize("link", ["", OTHER_PAYEE], ids=["no link", "own link"])
async def test_a_genuine_water_appeal_with_the_demo_photo_is_no_match(
    live_deps: PipelineDeps, tmp_path: Path, link: str
) -> None:
    result = await check(live_deps, tmp_path, WATER_APPEAL + link, WELL_PHOTO)

    assert (result.code, result.entry) == (VerdictCode.NO_MATCH, None)


async def test_a_real_entrys_own_appeal_with_the_demo_photo_is_verified(
    live_deps: PipelineDeps, tmp_path: Path
) -> None:
    text = f"{REAL.story_text}\n{REAL.official_url}"

    result = await check(live_deps, tmp_path, text, WELL_PHOTO)

    assert (result.code, result.entry) == (VerdictCode.VERIFIED_MATCH, REAL)


def registry_with_photos(image_dir: Path, *entries: tuple[RegistryEntry, Path]) -> Registry:
    """Entries whose photo is a file, since the live real entries keep only hashes (E20)."""
    image_dir.mkdir()
    placed: list[RegistryEntry] = []
    for entry, photo in entries:
        shutil.copy(photo, image_dir / f"{entry.id}.jpg")
        image = RegistryImage(path=f"{entry.id}.jpg")
        placed.append(entry.model_copy(update={"images": (image,)}))
    return Registry(placed)


async def test_the_demo_photo_does_not_hide_a_copy_of_a_real_entrys_photo(tmp_path: Path) -> None:
    image_dir = tmp_path / "registry"
    registry = registry_with_photos(image_dir, (WELL, WELL_PHOTO), (REAL, REAL_PHOTO))
    deps = with_photo_read(registry, image_dir)

    result = await check(deps, tmp_path, WATER_APPEAL + OTHER_PAYEE, WELL_PHOTO, REAL_PHOTO)

    assert result.code is VerdictCode.COPY_DIFFERENT_PAYEE
    assert result.entry is not None and result.entry.id == REAL.id


@pytest.mark.parametrize(
    ("entry", "matches"),
    [
        (REAL, True),
        (WELL.model_copy(update={"id": "sample-water-well"}), True),
        (WELL, False),
    ],
    ids=["real", "sample without the demo prefix", "demo"],
)
async def test_only_a_demo_entry_needs_its_story(
    tmp_path: Path, entry: RegistryEntry, matches: bool
) -> None:
    image_dir = tmp_path / "registry"
    deps = with_photo_read(registry_with_photos(image_dir, (entry, WELL_PHOTO)), image_dir)

    result = await check(deps, tmp_path, "", WELL_PHOTO)

    assert by_check(result)[ST].outcome is NI
    image = by_check(result)[IM]
    assert (image.outcome, image.entry_id) == ((M, entry.id) if matches else (NM, None))


async def test_a_weak_story_score_does_not_bring_the_demo_photo_back(
    live_deps: PipelineDeps, tmp_path: Path
) -> None:
    text = (
        "Salaam all. The pump in our grandmother's village broke in the spring. The fund pays for"
        " drilling one well, a hand pump and a year of repairs. Please share this with family."
    )

    result = await check(live_deps, tmp_path, text, WELL_PHOTO)

    story = by_check(result)[ST]
    assert (story.outcome, story.entry_id) == (NM, WELL.id), story
    assert by_check(result)[IM].outcome is NM
    assert (result.code, result.entry) == (VerdictCode.NO_MATCH, None)


async def test_the_examples_keep_their_verdicts(live_deps: PipelineDeps, tmp_path: Path) -> None:
    copy, verified = (
        json.loads((EXAMPLES_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("copy", "verified")
    )
    copied_entry = live_entry(copy["image_of"])
    photo = copied_entry.images[0].path
    assert photo is not None and verified["image_of"] is None

    copied = await check(live_deps, tmp_path, copy["text"], DATA_DIR / photo)
    genuine = await check(live_deps, tmp_path, verified["text"])

    assert (copied.code, copied.entry) == (VerdictCode.COPY_DIFFERENT_PAYEE, copied_entry)
    image = by_check(copied)[IM]
    assert (image.outcome, image.entry_id) == (M, copied_entry.id)
    assert (genuine.code, genuine.entry) == (VerdictCode.VERIFIED_MATCH, WELL)
