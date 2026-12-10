"""Plan section 3.8 tests 12 to 14 without a database; test_routes_db.py covers the SQL."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.give.router import GENERAL_FALLBACK
from app.give.routes import tap_counter
from app.main import app
from app.shared.db import DatabaseError

SAVED = "https://www.launchgood.com/v4/campaign/example-saved-campaign"


@pytest.fixture
def client_and_taps() -> Iterator[tuple[TestClient, list[int]]]:
    taps: list[int] = []

    async def counter(result_id: int) -> str | None:
        taps.append(result_id)
        if result_id == 13:
            raise DatabaseError("connection refused")
        return SAVED if result_id == 7 else None

    app.dependency_overrides[tap_counter] = lambda: counter
    yield TestClient(app, follow_redirects=False), taps
    app.dependency_overrides.clear()


def test_12_a_saved_result_redirects_to_its_give_url_and_counts_the_tap(
    client_and_taps: tuple[TestClient, list[int]],
) -> None:
    client, taps = client_and_taps
    response = client.get("/give/7")
    assert (response.status_code, response.headers["location"]) == (302, SAVED)
    assert taps == [7]


def test_13_a_url_in_the_request_is_ignored(
    client_and_taps: tuple[TestClient, list[int]],
) -> None:
    client, _ = client_and_taps
    response = client.get("/give/7", params={"url": "https://evil.example"})
    assert response.headers["location"] == SAVED


def test_14_an_unknown_result_is_404(client_and_taps: tuple[TestClient, list[int]]) -> None:
    client, _ = client_and_taps
    response = client.get("/give/999999")
    assert response.status_code == 404
    assert response.text == "We could not find that result."


def test_a_database_error_still_sends_the_donor_to_the_general_link(
    client_and_taps: tuple[TestClient, list[int]],
) -> None:
    client, _ = client_and_taps
    response = client.get("/give/13")
    assert (response.status_code, response.headers["location"]) == (302, GENERAL_FALLBACK.url)


@pytest.mark.parametrize("result_id", ["abc", "7x", "-7", "\u0667"])
def test_an_id_that_is_not_a_number_is_404(
    client_and_taps: tuple[TestClient, list[int]], result_id: str
) -> None:
    client, taps = client_and_taps
    response = client.get(f"/give/{result_id}")
    assert (response.status_code, response.text) == (404, "We could not find that result.")
    assert taps == []
