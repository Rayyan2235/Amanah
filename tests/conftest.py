from collections.abc import Generator

import pytest

SKIP_IS_NOT_DONE = (
    "Skipped and xfail tests count as not done. Fix the code or the test; "
    "if the test is wrong, delete it and say why in the commit message."
)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.skipped:
        report.outcome = "failed"
        report.longrepr = SKIP_IS_NOT_DONE
    return report
