"""Run the 30 labelled appeals through the pipeline and fail on any wrong VERIFIED or missed copy.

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
from eval.cases import TEST_SET_DIR, EvalCase, load_cases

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
    def missed_copy(self) -> bool:
        return self.case.expected_code is VerdictCode.COPY_DIFFERENT_PAYEE and not self.right


def pipeline_is_pending() -> bool:
    return not hasattr(importlib.import_module("app.pipeline"), "check_appeal")


def pipeline_runner() -> Runner:
    """The one place the eval calls the pipeline (E26, E27)."""
    raise RuntimeError(
        "app.pipeline.check_appeal exists, so the eval must run it. Build the deps here from "
        "the sample registry (eval.cases.load_sample_registry), extract_llm=None and a fixture "
        "http client over eval.cases.load_recorded_http, then call check_appeal(Appeal(text=..., "
        "image_paths=..., channel=Channel.EVAL), deps) and return Got(result.code, entry id)."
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
    gate_failures = 0
    for outcome in outcomes:
        if outcome.right:
            continue
        if outcome.wrong_verified:
            label = "wrong VERIFIED"
        elif outcome.missed_copy:
            label = "missed copy"
        else:
            label = "wrong"
        gate_failures += label != "wrong"
        got = f"{outcome.got.code} {outcome.got.entry_id}"
        expected = f"{outcome.case.expected_code} {outcome.case.expected_entry_id}"
        out.write(f"{label}: {outcome.case.id}: expected {expected}, got {got}\n")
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
