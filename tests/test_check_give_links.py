"""The give safely link check (E33) with a stub client: nothing here reaches the network."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.give.campaigns import load_campaigns
from app.give.router import GENERAL_FALLBACK
from app.registry.loader import load_registry
from app.shared.http import FetchError, FetchResult
from eval.check_give_links import (
    GiveLinkSource,
    LinkStatus,
    check_links,
    give_links,
    report,
)

pytestmark = pytest.mark.anyio


WATER = "https://give.example/water"


class StubHttp:
    def __init__(self, answers: dict[str, int | str | tuple[int, str]]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    async def fetch_public(self, url: str) -> FetchResult:
        self.asked.append(url)
        answer = self.answers.get(url, 200)
        if isinstance(answer, str):
            raise FetchError(answer)
        status, final = answer if isinstance(answer, tuple) else (answer, url)
        return FetchResult(status=status, url=final, hops=(url, final), body=b"")


def test_every_campaign_the_fallback_and_each_real_registry_page_are_listed() -> None:
    urls = [link.url for link in give_links()]

    assert {campaign.url for campaign in load_campaigns()} <= set(urls)
    assert GENERAL_FALLBACK.url in urls
    real_pages = {
        str(entry.official_url)
        for entry in load_registry()
        if entry.official_url.scheme == "https" and not entry.id.startswith("demo-")
    }
    assert real_pages <= set(urls)
    assert not [url for url in urls if "example." in url]


async def test_each_link_is_opened_once_and_failures_are_kept() -> None:
    links = [
        GiveLinkSource("cause:water", "Water", "https://give.example/water"),
        GiveLinkSource("cause:food", "Food", "https://give.example/food"),
        GiveLinkSource("general_fallback", "Zakat", "https://give.example/zakat"),
    ]
    http = StubHttp({"https://give.example/food": 404, "https://give.example/zakat": "timed out"})

    statuses = await check_links(links, http)

    assert sorted(http.asked) == sorted(link.url for link in links)
    assert [(s.status, s.error, s.ok) for s in statuses] == [
        (200, None, True),
        (404, None, False),
        (None, "timed out", False),
    ]


def test_the_report_is_saved_by_date_and_fails_when_a_link_does_not_answer_200(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    statuses = [
        LinkStatus("cause:water", "Water", "https://give.example/water", 200, WATER, None),
        LinkStatus("cause:food", "Food", "https://give.example/food", 404, "y", None),
    ]
    checked_at = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)

    assert report(statuses, checked_at, tmp_path) == 1
    saved = json.loads((tmp_path / "2026-12-10.json").read_text(encoding="utf-8"))
    assert saved["links"] == 2 and saved["failing"] == 1
    assert [status["ok"] for status in saved["statuses"]] == [True, False]
    out = capsys.readouterr().out
    assert "1 of 2 give safely links answered 200" in out
    assert "failed: cause:food: https://give.example/food: 404 at y" in out


def test_the_report_passes_when_every_link_answers_200(tmp_path: Path) -> None:
    ok = LinkStatus("cause:water", "Water", "https://give.example/water", 200, WATER, None)

    assert report([ok], datetime(2026, 12, 10, tzinfo=UTC), tmp_path) == 0


async def test_a_link_that_redirects_to_another_page_is_moved_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ended = GiveLinkSource("cause:sudan", "Sudan", "https://give.example/campaign/sudan")
    http = StubHttp({ended.url: (200, "https://give.example/discover")})

    [status] = await check_links([ended], http)

    assert status.outcome == "moved" and not status.ok
    assert report([status], datetime(2026, 12, 10, tzinfo=UTC), tmp_path) == 1
    assert "moved: cause:sudan: https://give.example/campaign/sudan: 200 at" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "final_url",
    [
        "https://give.example/campaign/sudan",
        "https://www.give.example/campaign/sudan/",
        "http://GIVE.example/campaign/sudan",
        "https://give.example/campaign/Sudan",
    ],
)
async def test_the_same_page_with_www_scheme_or_a_slash_changed_is_not_moved(
    final_url: str,
) -> None:
    link = GiveLinkSource("cause:sudan", "Sudan", "https://give.example/campaign/sudan")

    [status] = await check_links([link], StubHttp({link.url: (200, final_url)}))

    assert status.ok


def test_a_403_asks_for_a_hand_check_in_a_browser(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    refused = LinkStatus("cause:gaza", "Gaza", "https://give.example/gaza", 403, "z", None)

    assert report([refused], datetime(2026, 12, 10, tzinfo=UTC), tmp_path) == 1
    out = capsys.readouterr().out
    assert "refused_script: cause:gaza" in out
    assert "Open each one by hand in a browser" in out
