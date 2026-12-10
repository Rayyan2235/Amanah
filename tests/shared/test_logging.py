import logging

import pytest

from app.shared.logging import get_logger


def test_get_logger_logs_under_the_app_namespace(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        get_logger("pipeline").info("checked appeal in %d ms", 120)

    assert [(r.name, r.getMessage()) for r in caplog.records] == [
        ("amanah.pipeline", "checked appeal in 120 ms")
    ]
