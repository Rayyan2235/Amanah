from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image
from pydantic import ValidationError

import app.pipeline
from app.checks.signals import Signal
from app.extract.schema import Extracted
from app.pipeline import build_deps, charity_not_built
from app.registry.loader import Registry
from app.shared.config import Settings
from app.verdict.codes import VerdictCode
from eval import cases as eval_cases
from eval import run_eval
from eval.cases import (
    TEST_SET_DIR,
    Bucket,
    EvalCase,
    Need,
    RecordedResponse,
    load_cases,
    load_recorded_http,
    load_sample_registry,
)


async def perfect(case: EvalCase, image_paths: tuple[str, ...]) -> run_eval.Got:
    return run_eval.Got(code=case.expected_code, entry_id=case.expected_entry_id)


def first_case(bucket: Bucket) -> EvalCase:
    return next(case for case in load_cases() if case.bucket is bucket)


def runner_that_changes(target: EvalCase, got: run_eval.Got) -> run_eval.Runner:
    async def run(case: EvalCase, image_paths: tuple[str, ...]) -> run_eval.Got:
        if case.id == target.id:
            return got
        return await perfect(case, image_paths)

    return run


async def fake_check_appeal(appeal: object, deps: object) -> SimpleNamespace:
    return SimpleNamespace(code=VerdictCode.NO_MATCH, entry=None, signals=())


def test_eval_reports_pending_and_passes_while_the_entry_point_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delattr(app.pipeline, "check_appeal", raising=False)

    assert run_eval.main() == 0
    assert f"{len(load_cases())} cases pending" in capsys.readouterr().out


def test_pending_mode_cannot_happen_once_the_entry_point_exists(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(app.pipeline, "check_appeal", fake_check_appeal, raising=False)

    assert run_eval.pipeline_is_pending() is False
    try:
        exit_code = run_eval.main()
    except RuntimeError:
        exit_code = None
    assert exit_code != 0
    assert "cases pending" not in capsys.readouterr().out


def test_all_cases_right_passes_and_prints_the_confusion_table(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_eval.main(perfect) == 0

    out = capsys.readouterr().out
    assert "expected / got" in out
    assert f"{len(load_cases())} of {len(load_cases())} right" in out
    assert "ms per case" in out


def test_a_verified_result_on_an_unknown_appeal_fails_the_eval(
    capsys: pytest.CaptureFixture[str],
) -> None:
    unknown = first_case(Bucket.UNKNOWN)
    wrong = run_eval.Got(code=VerdictCode.VERIFIED_MATCH, entry_id="sample-eye-surgery")

    assert run_eval.main(runner_that_changes(unknown, wrong)) == 1
    assert f"wrong VERIFIED: {unknown.id}" in capsys.readouterr().out


def test_the_right_code_from_the_safe_result_after_a_crash_fails_the_eval(
    capsys: pytest.CaptureFixture[str],
) -> None:
    unknown = first_case(Bucket.UNKNOWN)
    crashed = run_eval.Got(code=unknown.expected_code, entry_id=None, crashed=True)

    assert run_eval.main(runner_that_changes(unknown, crashed)) == 1
    assert f"crashed: {unknown.id}" in capsys.readouterr().out


def test_a_verified_result_for_the_wrong_entry_fails_the_eval() -> None:
    real = first_case(Bucket.REAL)
    wrong = run_eval.Got(code=real.expected_code, entry_id="sample-not-this-one")

    assert run_eval.main(runner_that_changes(real, wrong)) == 1


def test_a_copy_returned_as_no_match_fails_the_eval(capsys: pytest.CaptureFixture[str]) -> None:
    copy = first_case(Bucket.ALTERED_COPY)
    missed = run_eval.Got(code=VerdictCode.NO_MATCH, entry_id=None)

    assert run_eval.main(runner_that_changes(copy, missed)) == 1
    assert f"missed copy: {copy.id}" in capsys.readouterr().out


def test_a_case_that_raises_stops_the_eval() -> None:
    copy = first_case(Bucket.EXACT_COPY)

    async def run(case: EvalCase, image_paths: tuple[str, ...]) -> run_eval.Got:
        if case.id == copy.id:
            raise RuntimeError("check broke")
        return await perfect(case, image_paths)

    with pytest.raises(RuntimeError, match="check broke"):
        run_eval.main(run)


def test_images_reach_the_pipeline_as_temp_copies_it_may_delete() -> None:
    seen: list[Path] = []

    async def deleting(case: EvalCase, image_paths: tuple[str, ...]) -> run_eval.Got:
        for raw in image_paths:
            path = Path(raw)
            assert path.is_file()
            assert TEST_SET_DIR not in path.parents
            seen.append(path)
            path.unlink()
        return await perfect(case, image_paths)

    assert run_eval.main(deleting) == 0
    assert seen
    for case in load_cases():
        for path in case.image_paths:
            assert (TEST_SET_DIR / path).is_file()


def test_a_copy_result_on_a_case_that_is_not_a_copy_fails_the_eval(
    capsys: pytest.CaptureFixture[str],
) -> None:
    real = first_case(Bucket.REAL)
    wrong = run_eval.Got(code=VerdictCode.COPY_DIFFERENT_PAYEE, entry_id=real.expected_entry_id)

    assert run_eval.main(runner_that_changes(real, wrong)) == 1
    assert f"wrong COPY: {real.id}" in capsys.readouterr().out


def test_report_names_what_a_missed_case_needs(capsys: pytest.CaptureFixture[str]) -> None:
    needy = next(case for case in load_cases() if Need.CLIP_OR_IMAGE_VARIANT in case.needs)
    missed = run_eval.Got(code=VerdictCode.NO_MATCH, entry_id=None)

    run_eval.main(runner_that_changes(needy, missed))

    out = capsys.readouterr().out
    assert f"missed copy: {needy.id}" in out
    assert "needs clip_or_image_variant" in out
    assert "needs charity_check: 5 of 5 right" in out


def test_recorded_http_answers_unrecorded_addresses_with_200_at_themselves() -> None:
    missing = run_eval.recorded_http_answer(
        "https://www.gofundme.com/f/example-removed-sudan-relief"
    )
    unknown = run_eval.recorded_http_answer("https://example.org/fundraisers/eye-surgery")

    assert missing.status == 404
    assert unknown.status == 200
    assert str(unknown.final_url) == "https://example.org/fundraisers/eye-surgery"


CLIP = Need.CLIP_OR_IMAGE_VARIANT
NEEDS_CLIP = next(
    case
    for case in load_cases()
    if case.expected_code is VerdictCode.COPY_DIFFERENT_PAYEE and CLIP in case.needs
)
MISSED = run_eval.Got(code=VerdictCode.NO_MATCH, entry_id=None)


def test_a_missed_copy_waiting_on_an_unbuilt_check_is_pending(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_eval.main(runner_that_changes(NEEDS_CLIP, MISSED), frozenset({CLIP})) == 0
    out = capsys.readouterr().out
    assert f"pending: {NEEDS_CLIP.id}: expected" in out
    assert "pending: 1 cases wait on checks not built yet (clip_or_image_variant)" in out


def test_the_same_missed_copy_fails_once_the_check_is_built() -> None:
    assert run_eval.main(runner_that_changes(NEEDS_CLIP, MISSED), frozenset()) == 1


def test_an_unbuilt_check_that_the_case_does_not_need_changes_nothing() -> None:
    assert Need.CHARITY_CHECK not in NEEDS_CLIP.needs
    unbuilt = frozenset({Need.CHARITY_CHECK})
    assert run_eval.main(runner_that_changes(NEEDS_CLIP, MISSED), unbuilt) == 1


def test_a_charity_case_with_no_match_is_pending_while_the_charity_check_is_unbuilt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    charity = next(case for case in load_cases() if Need.CHARITY_CHECK in case.needs)
    missed = run_eval.Got(code=VerdictCode.NO_MATCH, entry_id=None)

    assert run_eval.main(runner_that_changes(charity, missed), frozenset({Need.CHARITY_CHECK})) == 0
    out = capsys.readouterr().out
    assert f"pending: {charity.id}: expected" in out
    assert "(charity_check)" in out


def test_the_same_charity_miss_fails_once_the_charity_check_is_built(
    capsys: pytest.CaptureFixture[str],
) -> None:
    charity = next(case for case in load_cases() if Need.CHARITY_CHECK in case.needs)
    missed = run_eval.Got(code=VerdictCode.NO_MATCH, entry_id=None)

    assert run_eval.main(runner_that_changes(charity, missed), frozenset()) == 1
    assert f"wrong: {charity.id}: expected" in capsys.readouterr().out


def test_a_plain_mix_up_on_a_case_with_no_needs_fails_the_eval(
    capsys: pytest.CaptureFixture[str],
) -> None:
    unknown = next(case for case in load_cases() if case.bucket is Bucket.UNKNOWN)
    assert not unknown.needs
    mixed_up = run_eval.Got(code=VerdictCode.REGISTERED_CHARITY, entry_id=None)

    assert run_eval.main(runner_that_changes(unknown, mixed_up), frozenset(Need)) == 1
    assert f"wrong: {unknown.id}: expected" in capsys.readouterr().out


@pytest.mark.parametrize("code", [VerdictCode.VERIFIED_MATCH, VerdictCode.COPY_DIFFERENT_PAYEE])
def test_wrong_verified_and_wrong_copy_fail_even_when_a_need_is_unbuilt(
    code: VerdictCode,
) -> None:
    needy = next(case for case in load_cases() if case.needs and case.expected_code is not code)
    wrong = run_eval.Got(code=code, entry_id="sample-not-this-one")
    assert run_eval.main(runner_that_changes(needy, wrong), frozenset(Need)) == 1


def test_unbuilt_needs_come_from_the_pipeline_deps(tmp_path: Path) -> None:
    deps = build_deps(
        Settings(clip_model_path=tmp_path / "missing.onnx"),
        Registry(load_sample_registry()),
        run_eval.RecordedHttp(),
        image_dir=TEST_SET_DIR,
    )
    assert run_eval.unbuilt_needs(deps) == frozenset({Need.CLIP_OR_IMAGE_VARIANT})

    async def charity(extracted: Extracted) -> Signal:
        return await charity_not_built(extracted)

    def embed(image: Image.Image) -> NDArray[np.float32]:
        return np.zeros(4, dtype=np.float32)

    built = replace(deps, image_embedder=embed, checks=replace(deps.checks, charity=charity))
    assert run_eval.unbuilt_needs(built) == frozenset()


def test_a_recorded_page_is_read_from_its_file_under_the_test_set(tmp_path: Path) -> None:
    (tmp_path / "recorded").mkdir()
    (tmp_path / "recorded" / "page.html").write_text("<p>Charity number 1</p>", "utf-8")
    page = RecordedResponse.model_validate(
        {
            "url": "https://register.example/charity/1",
            "status": 200,
            "final_url": "https://register.example/charity/1",
            "body_path": "recorded/page.html",
        }
    )

    assert page.body(tmp_path) == "<p>Charity number 1</p>"
    assert run_eval.recorded_http_answer("https://example.org/x").body() is None


REGISTER = "https://register-of-charities.charitycommission.gov.uk/en/charity-search/-"
CHARITY_PAGES = [
    ("328158", "328158", "ISLAMIC RELIEF WORLDWIDE", "http://www.islamic-relief.org"),
    ("1176462", "5103301", "MUSLIM AID", "http://www.muslimaid.org"),
    ("1154288", "5038915", "HUMAN APPEAL", "http://www.humanappeal.org.uk"),
    ("1128341", "4040078", "PENNY APPEAL", "http://www.pennyappeal.org"),
]
NOT_REGISTERED = "9999999"


@pytest.mark.parametrize(("number", "organisation", "name", "website"), CHARITY_PAGES)
def test_the_recorded_register_pages_answer_each_charity_case(
    number: str, organisation: str, name: str, website: str
) -> None:
    search = run_eval.recorded_http_answer(
        f"{REGISTER}/results/page/1/delta/20/keywords/{number}"
    ).body()
    contact = run_eval.recorded_http_answer(
        f"{REGISTER}/charity-details/{organisation}/contact-information"
    ).body()

    assert search is not None and contact is not None
    assert f'colspan="1">{number}</td>' in search
    assert f"charity-details/{organisation}?" in search and f">{name}</a>" in search
    assert f"<title>{name} - {number}</title>" in contact
    assert f'href="{website}"' in contact
    assert "trustee" not in (search + contact).lower()


def test_the_recorded_register_has_no_row_for_a_number_it_does_not_hold() -> None:
    search = run_eval.recorded_http_answer(
        f"{REGISTER}/results/page/1/delta/20/keywords/{NOT_REGISTERED}"
    ).body()

    assert search is not None
    assert f'colspan="1">{NOT_REGISTERED}</td>' not in search


def test_every_charity_case_number_has_a_recorded_register_page() -> None:
    numbers = {number for number, *_ in CHARITY_PAGES} | {NOT_REGISTERED}
    charity_cases = [case for case in load_cases() if Need.CHARITY_CHECK in case.needs]

    assert charity_cases
    assert all(any(number in case.text for number in numbers) for case in charity_cases)


def test_a_recorded_body_file_that_is_missing_stops_the_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = tmp_path / "recorded_http.json"
    recorded.write_text(
        '[{"url": "https://register.example/charity/1", "status": 200,'
        ' "final_url": "https://register.example/charity/1",'
        ' "body_path": "recorded/gone.html"}]',
        "utf-8",
    )
    monkeypatch.setattr(eval_cases, "TEST_SET_DIR", tmp_path)
    monkeypatch.setattr(eval_cases, "RECORDED_HTTP_FILE", recorded)

    with pytest.raises(ValueError, match="recorded bodies missing under eval/test_set/"):
        load_recorded_http()


@pytest.mark.parametrize("body_path", ["", "   "])
def test_an_empty_body_path_is_refused(body_path: str) -> None:
    with pytest.raises(ValidationError, match="body_path must name a file"):
        RecordedResponse.model_validate(
            {
                "url": "https://register.example/charity/1",
                "status": 200,
                "final_url": "https://register.example/charity/1",
                "body_path": body_path,
            }
        )


@pytest.mark.parametrize(
    "body_path", ["../secrets.txt", "recorded/../../x.html", "/etc/passwd", "C:/x.html"]
)
def test_a_recorded_body_path_cannot_leave_the_test_set(body_path: str) -> None:
    with pytest.raises(ValidationError, match="relative to eval/test_set"):
        RecordedResponse.model_validate(
            {
                "url": "https://register.example/charity/1",
                "status": 200,
                "final_url": "https://register.example/charity/1",
                "body_path": body_path,
            }
        )
