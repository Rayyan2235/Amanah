"""Run the labelled appeals through the pipeline.

The run fails on any wrong VERIFIED result, any missed copy, and any COPY result on an appeal
that is not a copy (E37), because that result points at a real family.

Until app.pipeline.check_appeal exists, every case is reported as pending and the run passes,
so other pull requests can merge. Once it exists, the eval always runs it.
"""

import asyncio
import importlib
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from app.verdict.codes import VerdictCode
from eval.cases import (
    TEST_SET_DIR,
    EvalCase,
    Need,
    RecordedResponse,
    load_cases,
    load_recorded_http,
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
    code: VerdictCode
    entry_id: str | None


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


def pipeline_runner() -> Runner:
    """The one place the eval calls the pipeline (E26, E27)."""
    raise RuntimeError(
        "app.pipeline.check_appeal exists, so the eval must run it. Build the deps here from "
        "the sample registry (eval.cases.load_sample_registry), a recorded extractor serving "
        "each case's image_text (E30: an empty string means read with no text, None means "
        "unread) and a fixture http client answering with recorded_http_answer, then call "
        "check_appeal(Appeal(text=..., image_paths=..., channel=Channel.EVAL), deps) and "
        "return Got(result.code, entry id)."
    )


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


def report(outcomes: list[Outcome]) -> int:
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
    for outcome in outcomes:
        if outcome.right:
            continue
        if outcome.wrong_verified:
            label = "wrong VERIFIED"
        elif outcome.wrong_copy:
            label = "wrong COPY"
        elif outcome.missed_copy:
            label = "missed copy"
        else:
            label = "wrong"
        gate_failures += label != "wrong"
        got = f"{outcome.got.code} {outcome.got.entry_id}"
        expected = f"{outcome.case.expected_code} {outcome.case.expected_entry_id}"
        needs = f" (needs {', '.join(outcome.case.needs)})" if outcome.case.needs else ""
        out.write(f"{label}: {outcome.case.id}: expected {expected}, got {got}{needs}\n")
    return 1 if gate_failures else 0


def main(runner: Runner | None = None) -> int:
    cases = load_cases()
    if runner is None:
        if pipeline_is_pending():
            sys.stdout.write(
                f"eval: {len(cases)} cases pending, app.pipeline.check_appeal does not exist yet\n"
            )
            return 0
        runner = pipeline_runner()
    return report(asyncio.run(run_cases(cases, runner)))


if __name__ == "__main__":
    sys.exit(main())
