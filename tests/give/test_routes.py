"""Plan section 3.8 tests 12 to 14 without a database; test_routes_db.py covers the SQL."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.give.router import GENERAL_FALLBACK
from app.give.routes import tap_counter
from app.main import app
from app.shared.config import MissingSecretError
from app.shared.db import DatabaseError

SAVED = "https://www.launchgood.com/v4/campaign/example-saved-campaign"
# Public ids, the shape secrets.token_urlsafe(12) makes (E58).
KNOWN = "aB3dE5fG7hJ9kL1m"
DOWN = "dOwN-dOwN_dOwN-1"
UNSET = "uNsEt-uNsEt_uN-2"


@pytest.fixture
def client_and_taps() -> Iterator[tuple[TestClient, list[str]]]:
    taps: list[str] = []

    async def counter(public_id: str) -> str | None:
        taps.append(public_id)
        if public_id == DOWN:
            raise DatabaseError("connection refused")
        if public_id == UNSET:
            raise MissingSecretError("DATABASE_URL is not set.")
        return SAVED if public_id == KNOWN else None

    app.dependency_overrides[tap_counter] = lambda: counter
    yield TestClient(app, follow_redirects=False), taps
    app.dependency_overrides.clear()


def test_12_a_saved_result_redirects_to_its_give_url_and_counts_the_tap(
    client_and_taps: tuple[TestClient, list[str]],
) -> None:
    client, taps = client_and_taps
    response = client.get(f"/give/{KNOWN}")
    assert (response.status_code, response.headers["location"]) == (302, SAVED)
    assert taps == [KNOWN]


def test_13_a_url_in_the_request_is_ignored(
    client_and_taps: tuple[TestClient, list[str]],
) -> None:
    client, _ = client_and_taps
    response = client.get(f"/give/{KNOWN}", params={"url": "https://evil.example"})
    assert response.headers["location"] == SAVED


def test_14_an_unknown_result_is_404(client_and_taps: tuple[TestClient, list[str]]) -> None:
    client, _ = client_and_taps
    response = client.get("/give/zZ9yY8xX7wW6vV5u")
    assert response.status_code == 404
    assert response.text == "We could not find that result."


@pytest.mark.parametrize("broken", [DOWN, UNSET], ids=["database-error", "no-database-url"])
def test_a_database_that_fails_still_sends_the_donor_to_the_general_link(
    client_and_taps: tuple[TestClient, list[str]], broken: str
) -> None:
    client, _ = client_and_taps
    response = client.get(f"/give/{broken}")
    assert (response.status_code, response.headers["location"]) == (302, GENERAL_FALLBACK.url)


@pytest.mark.parametrize(
    "not_an_id", ["1", "7", "999999", "abc", KNOWN + "x", KNOWN[:-1] + "!", "\u0667"]
)
def test_a_number_or_any_other_shape_is_404_and_never_looked_up(
    client_and_taps: tuple[TestClient, list[str]], not_an_id: str
) -> None:
    """E58: a sequential id must not walk other donors' results or count their taps."""
    client, taps = client_and_taps
    response = client.get(f"/give/{not_an_id}")
    assert (response.status_code, response.text) == (404, "We could not find that result.")
    assert taps == []
