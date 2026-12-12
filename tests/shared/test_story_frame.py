"""The story's frame function is JavaScript, so Node runs its tests (plan 12.8)."""

import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).with_name("story_frame.test.js")


def test_the_story_frames_hold_at_every_size() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.fail("The story frame tests need Node. Install Node 20 or later.")
    ran = subprocess.run(
        [node, "--test", str(TESTS)], capture_output=True, encoding="utf-8", check=False
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
