"""Run the labelled appeals through the pipeline.

The run fails on any case whose code or entry is wrong (E50 update). A wrong VERIFIED result,
a missed copy and a COPY result on an appeal that is not a copy (E37) are named as such,
because each points at a real family.

A case that needs a check the pipeline does not have yet, and is not right, is reported as
pending, not as a failure (E50). What is built comes from the pipeline's own deps, so the case
is enforced as soon as that check is wired in. Wrong VERIFIED and wrong COPY always fail.

Until app.pipeline.check_appeal exists, every case is reported as pending and the run passes,
so other pull requests can merge. Once it exists, the eval always runs it.
"""

import asyncio
import importlib
import logging
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

from app import pipeline
from app.extract.regex import extract_regex
from app.extract.schema import Extracted
from app.registry.loader import Registry
from app.shared.config import Settings
from app.shared.http import FetchResult
from app.shared.logging import APP_LOGGER
from app.verdict.codes import VerdictCode
from eval.cases import (
    TEST_SET_DIR,
    EvalCase,
    Need,
    RecordedResponse,
    load_cases,
    load_recorded_http,
    load_sample_registry,
)

VERIFIED = {VerdictCode.VERIFIED_MATCH, VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL}
TABLE_CORNER = "expected / got"
COLUMN_LABELS = {
    VerdictCode.COPY_DIFFERENT_PAYEE: "COPY",
    VerdictCode.VERIFIED_MATCH: "VERIFIED",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: "VIA_ORIGIN",
    VerdictCode.REGISTERED_CHARITY: "CHARITY",
    VerdictCode.NO_MATCH: "NO_MATCH",
}


@dataclass(frozen=True)
class Got:
    """crashed: a check or the wording raised, and the pipeline answered with its safe result.
    That answer has the right code for a donor, so the eval must count it as wrong itself."""

    code: VerdictCode
    entry_id: str | None
    crashed: bool = False


Runner = Callable[[EvalCase, tuple[str, ...]], Awaitable[Got]]


@dataclass(frozen=True)
class Outcome:
    case: EvalCase
    got: Got
    ms: int

    @property
    def right(self) -> bool:
        return self.got == Got(self.case.expected_code, self.case.expected_entry_id)

    @property
    def wrong_verified(self) -> bool:
        return self.got.code in VERIFIED and not self.right

    @property
    def wrong_copy(self) -> bool:
        return (
            self.got.code is VerdictCode.COPY_DIFFERENT_PAYEE
            and self.case.expected_code is not VerdictCode.COPY_DIFFERENT_PAYEE
        )

    @property
    def missed_copy(self) -> bool:
        return self.case.expected_code is VerdictCode.COPY_DIFFERENT_PAYEE and not self.right


def pipeline_is_pending() -> bool:
    return not hasattr(importlib.import_module("app.pipeline"), "check_appeal")


def recorded_http_answer(url: str) -> RecordedResponse:
    """The fixture http client's answer (E27): the recorded one, else 200 at the same address."""
    recorded = load_recorded_http().get(url)
    if recorded is not None:
        return recorded
    return RecordedResponse.model_validate({"url": url, "status": 200, "final_url": url})


class RecordedHttp:
    """The fixture http client (E27): the eval never touches the network."""

    async def fetch_public(self, url: str) -> FetchResult:
        answer = recorded_http_answer(url)
        final = str(answer.final_url)
        body = (answer.body() or "").encode()
        return FetchResult(answer.status, final, tuple(dict.fromkeys((url, final))), body)


def recorded_extractor(image_text: str) -> pipeline.LlmExtractor:
    """Serves a screenshot case's recorded image text as if the LLM had read it (E30)."""

    async def extract(text: str, image_paths: tuple[str, ...]) -> Extracted:
        return extract_regex("\n".join(part for part in (text, image_text) if part))

    return extract


def unbuilt_needs(deps: pipeline.PipelineDeps) -> frozenset[Need]:
    """The needs the pipeline cannot meet yet, read from its deps, never from a list (E50)."""
    unbuilt: set[Need] = set()
    if not deps.clip_bound:
        unbuilt.add(Need.CLIP_OR_IMAGE_VARIANT)
    if not deps.charity_bound:
        unbuilt.add(Need.CHARITY_CHECK)
    return frozenset(unbuilt)


def pipeline_runner() -> tuple[Runner, frozenset[Need]]:
    """The one place the eval calls the pipeline (E26, E27), with the needs it cannot meet."""
    registry = Registry(load_sample_registry())
    deps = pipeline.build_deps(Settings(), registry, RecordedHttp(), image_dir=TEST_SET_DIR)

    async def run(case: EvalCase, image_paths: tuple[str, ...]) -> Got:
        extract_llm = None if case.image_text is None else recorded_extractor(case.image_text)
        appeal = pipeline.Appeal(
            text=case.text, image_paths=image_paths, channel=pipeline.Channel.EVAL
        )
        result = await pipeline.check_appeal(appeal, replace(deps, extract_llm=extract_llm))
        crashed = any(signal.evidence.get("error") == "exception" for signal in result.signals)
        return Got(result.code, result.entry.id if result.entry else None, crashed)

    return run, unbuilt_needs(deps)


def stage_images(case: EvalCase, workdir: Path) -> tuple[str, ...]:
    """Copy the case's images to a temp folder: the pipeline deletes the files it is given."""
    staged: list[str] = []
    for index, path in enumerate(case.image_paths):
        source = TEST_SET_DIR / path
        target = workdir / f"{case.id}-{index}{source.suffix}"
        shutil.copyfile(source, target)
        staged.append(str(target))
    return tuple(staged)


async def run_cases(cases: list[EvalCase], runner: Runner) -> list[Outcome]:
    outcomes: list[Outcome] = []
    with tempfile.TemporaryDirectory(prefix="amanah-eval-") as workdir:
        for case in cases:
            image_paths = stage_images(case, Path(workdir))
            start = time.perf_counter()
            got = await runner(case, image_paths)
            outcomes.append(Outcome(case, got, round((time.perf_counter() - start) * 1000)))
    return outcomes


def confusion_table(outcomes: list[Outcome]) -> str:
    codes = list(VerdictCode)
    counts = {(expected, got): 0 for expected in codes for got in codes}
    for outcome in outcomes:
        counts[(outcome.case.expected_code, outcome.got.code)] += 1
    width = max(len(code) for code in codes)
    header = f"{TABLE_CORNER:<{width}} " + " ".join(f"{COLUMN_LABELS[code]:>10}" for code in codes)
    rows = [
        f"{expected:<{width}} " + " ".join(f"{counts[(expected, got)]:>10}" for got in codes)
        for expected in codes
    ]
    return "\n".join([header, *rows])


def report(outcomes: list[Outcome], unbuilt: frozenset[Need] = frozenset()) -> int:
    out = sys.stdout
    out.write(confusion_table(outcomes) + "\n\n")
    out.write(f"{sum(outcome.right for outcome in outcomes)} of {len(outcomes)} right\n")
    times = [outcome.ms for outcome in outcomes]
    mean = sum(times) / len(times)
    out.write(f"ms per case: mean {mean:.0f}, max {max(times)}, total {sum(times)}\n")
    for need in Need:
        needing = [outcome for outcome in outcomes if need in outcome.case.needs]
        if needing:
            right = sum(outcome.right for outcome in needing)
            out.write(f"needs {need}: {right} of {len(needing)} right\n")
    gate_failures = 0
    pending = 0
    waiting: set[str] = set()
    for outcome in outcomes:
        if outcome.right:
            continue
        if outcome.wrong_verified:
            label = "wrong VERIFIED"
        elif outcome.wrong_copy:
            label = "wrong COPY"
        elif outcome.got.crashed:
            label = "crashed"
        elif unbuilt.intersection(outcome.case.needs):
            label = "pending"
            waiting.update(unbuilt.intersection(outcome.case.needs))
        elif outcome.missed_copy:
            label = "missed copy"
        else:
            label = "wrong"
        gate_failures += label != "pending"
        pending += label == "pending"
        got = f"{outcome.got.code} {outcome.got.entry_id}"
        got += " from the safe result after a crash" if outcome.got.crashed else ""
        expected = f"{outcome.case.expected_code} {outcome.case.expected_entry_id}"
        needs = f" (needs {', '.join(outcome.case.needs)})" if outcome.case.needs else ""
        out.write(f"{label}: {outcome.case.id}: expected {expected}, got {got}{needs}\n")
    if pending:
        needs = ", ".join(sorted(waiting))
        out.write(f"pending: {pending} cases wait on checks not built yet ({needs})\n")
    return 1 if gate_failures else 0


def main(runner: Runner | None = None, unbuilt: frozenset[Need] = frozenset()) -> int:
    cases = load_cases()
    if runner is None:
        if pipeline_is_pending():
            sys.stdout.write(
                f"eval: {len(cases)} cases pending, app.pipeline.check_appeal does not exist yet\n"
            )
            return 0
        logging.getLogger(APP_LOGGER).setLevel(logging.WARNING)
        runner, unbuilt = pipeline_runner()
    return report(asyncio.run(run_cases(cases, runner)), unbuilt)


if __name__ == "__main__":
    sys.exit(main())
