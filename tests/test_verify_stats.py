"""The verify skill's stats step expects the one state /stats shows in each setup."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

VERIFY_PY = Path(__file__).parents[1] / ".claude" / "skills" / "verify-amanah" / "verify.py"
UNAVAILABLE = (
    '<h1 class="heading-2">Counts are not available right now.</h1>\n  <p>Checking still works.</p>'
)


def load_verify() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_amanah_stats", VERIFY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "headline",
    [
        '<h1 class="headline">1 appeal checked.\n    <span class="muted">',
        '<h1 class="headline">2 appeals checked.\n    <span class="muted">',
        '<h1 class="headline">1,234 appeals checked.\n    <span class="muted">',
        '<h1 class="heading-2">No appeals checked yet.</h1>',
    ],
)
def test_with_a_database_any_count_or_the_empty_state_passes(headline: str) -> None:
    verify = load_verify()

    assert verify.stats_state_passed(headline, has_database=True)
    assert not verify.stats_state_passed(headline, has_database=False)


def test_with_a_database_the_unavailable_state_fails() -> None:
    verify = load_verify()

    assert not verify.stats_state_passed(UNAVAILABLE, has_database=True)


def test_with_no_database_only_the_unavailable_state_passes() -> None:
    verify = load_verify()

    assert verify.stats_state_passed(UNAVAILABLE, has_database=False)
    assert not verify.stats_state_passed("Counts are not available right now.", has_database=False)
