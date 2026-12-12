"""The app starts when its database does not, and says so without a detail from the error."""

import logging

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app
from app.shared.config import Settings, get_settings


def test_the_app_starts_when_the_tables_cannot_be_made(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def refused(settings: Settings) -> None:
        raise OSError("could not reach secret-host")

    caplog.set_level(logging.ERROR, logger="amanah")
    monkeypatch.setattr(main, "_create_tables", refused)
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:1/none")
    get_settings.cache_clear()
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    app.state.pipeline = None
    get_settings.cache_clear()

    assert "database not ready after OSError" in caplog.text
    assert "secret-host" not in caplog.text
