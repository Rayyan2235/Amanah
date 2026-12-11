"""E64: a demo entry matches by photo only when its invented story matches too.

A demo entry's picture may be a public photograph, so a genuine appeal can carry the same one.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_pipeline import E1, E2, IM, NI, NM, PA, ST, TO, M, by_check, gives, make_deps, run, sig

from app.checks.signals import Signal
from app.intake.web import EXAMPLES_DIR
from app.pipeline import Appeal, Channel, CheckResult, PipelineDeps, build_deps, check_appeal
from app.registry.loader import DATA_DIR, Registry, load_registry
from app.shared.config import Settings
from app.verdict import VerdictCode
from eval.run_eval import RecordedHttp, recorded_extractor

pytestmark = pytest.mark.anyio

LIVE = load_registry()
WELL_PHOTO = DATA_DIR / "images" / "demo-water-well-1.jpg"
WATER_APPEAL = (
    "Salaam all. The pump in our grandmother's village broke in the spring and forty families"
    " now buy water from a truck. We are raising 1,900 dollars for a new pump and the pipes."
)


@pytest.fixture(scope="module")
def live_deps() -> PipelineDeps:
    """The live registry and the real checks, with no network and the photo's text read (E30)."""
    deps = build_deps(Settings(), LIVE, RecordedHttp())
    return replace(deps, extract_llm=recorded_extractor(""))


async def check_with_photo(
    deps: PipelineDeps, tmp_path: Path, text: str, photo: Path
) -> CheckResult:
    copy = tmp_path / photo.name
    copy.write_bytes(photo.read_bytes())
    return await check_appeal(
        Appeal(text=text, image_paths=(str(copy),), channel=Channel.EVAL), deps
    )


@pytest.mark.parametrize(
    "link", ["", "\nhttps://www.gofundme.com/f/example-appeal"], ids=["no link", "own link"]
)
async def test_a_genuine_water_appeal_with_the_demo_photo_is_no_match(
    live_deps: PipelineDeps, tmp_path: Path, link: str
) -> None:
    result = await check_with_photo(live_deps, tmp_path, WATER_APPEAL + link, WELL_PHOTO)

    assert result.code is VerdictCode.NO_MATCH
    assert result.entry is None


async def test_a_real_entrys_own_appeal_with_the_demo_photo_is_verified(
    live_deps: PipelineDeps, tmp_path: Path
) -> None:
    real = LIVE.get("lg-yemen-together-water")
    assert real is not None
    text = f"{real.story_text}\n{real.official_url}"

    result = await check_with_photo(live_deps, tmp_path, text, WELL_PHOTO)

    assert result.code is VerdictCode.VERIFIED_MATCH
    assert result.entry == real


@pytest.mark.parametrize(
    ("name", "code", "entry_id"),
    [
        ("copy", VerdictCode.COPY_DIFFERENT_PAYEE, "demo-surgery-fund"),
        ("verified", VerdictCode.VERIFIED_MATCH, "demo-water-well"),
    ],
)
async def test_the_examples_keep_their_verdicts(
    live_deps: PipelineDeps, tmp_path: Path, name: str, code: VerdictCode, entry_id: str
) -> None:
    example = json.loads((EXAMPLES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    entry = LIVE.get(entry_id)
    assert entry is not None and entry.images[0].path is not None

    result = await check_with_photo(
        live_deps, tmp_path, example["text"], DATA_DIR / entry.images[0].path
    )

    assert (result.code, result.entry) == (code, entry)
    image = by_check(result)[IM]
    assert (image.outcome, image.entry_id) == (M, entry_id)


DEMO = E1.model_copy(update={"id": "demo-fund", "sample": True})


@pytest.mark.parametrize(
    "story", [sig(ST, NM), sig(ST, NM, "demo-fund"), sig(ST, NI), sig(ST, TO), sig(ST, M, "e2")]
)
async def test_a_demo_photo_match_without_its_story_is_dropped(story: Signal) -> None:
    deps = replace(
        make_deps(image=gives(sig(IM, M, "demo-fund")), story=gives(story)),
        registry=Registry([DEMO, E2]),
    )
    result = await run(deps)

    image = by_check(result)[IM]
    assert (image.outcome, image.entry_id) == (NM, None)
    assert result.entry == (E2 if story.outcome is M else None)
    assert by_check(result)[ST] == story


async def test_a_real_entry_still_matches_by_photo_alone() -> None:
    result = await run(make_deps(image=gives(sig(IM, M, "e1")), story=gives(sig(ST, NM))))

    assert result.code is VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL
    assert result.entry == E1
    assert by_check(result)[IM] == sig(IM, M, "e1")
    assert by_check(result)[PA].outcome is NI
