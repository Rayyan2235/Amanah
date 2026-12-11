from datetime import date
from typing import get_args

import pytest
from pydantic import HttpUrl

from app.give.campaigns import CAUSE_WORDS, GiveCampaign, load_campaigns
from app.give.router import GENERAL_FALLBACK, GiveLink, cause_word, route
from app.registry.models import RegistryEntry
from app.verdict import GiveKind

TODAY = date(2026, 12, 10)
ENTRY_URL = "https://www.example.org/fundraisers/example-surgery"
ENTRY = RegistryEntry.model_validate(
    {
        "id": "e1",
        "name": "Example surgery fund",
        "cause": "medical",
        "story_text": "A made up story for tests.",
        "official_url": ENTRY_URL,
        "payees": (ENTRY_URL,),
        "verified_by": "It is a made up entry for tests.",
        "verified_source_url": ENTRY_URL,
    }
)
CAMPAIGNS = load_campaigns()


def give(
    *,
    target: str = "cause_campaign",
    entry: RegistryEntry | None = None,
    charity_website: str | None = None,
    cause_text: str | None = None,
    appeal_text: str = "",
    today: date = TODAY,
    campaigns: tuple[GiveCampaign, ...] = CAMPAIGNS,
) -> GiveLink:
    return route(
        target=target,
        entry=entry,
        charity_website=charity_website,
        cause_text=cause_text,
        appeal_text=appeal_text,
        today=today,
        campaigns=campaigns,
    )


def first_campaign(cause: str) -> GiveCampaign:
    return next(campaign for campaign in CAMPAIGNS if campaign.cause == cause)


def test_1_original_page_gives_the_entry_page() -> None:
    link = give(target="original_page", entry=ENTRY)
    assert link == GiveLink(url=ENTRY_URL, kind="original_page", detail="example.org")


@pytest.mark.parametrize(
    "website",
    ["examplerelief.example", "https://examplerelief.example/", "http://examplerelief.example/x"],
)
def test_2_charity_site_gives_the_register_host(website: str) -> None:
    link = give(target="charity_site", charity_website=website)
    assert link == GiveLink(
        url="https://examplerelief.example", kind="charity_site", detail="examplerelief.example"
    )


@pytest.mark.parametrize(
    "website",
    [
        "javascript:alert(1)",
        "localhost",
        "exa mple.example",
        "1.2.3.4",
        "-bad-.example",
        "bad-.example",
        "examplerelief.-example",
    ],
)
def test_2b_a_charity_website_that_is_not_a_host_falls_through(website: str) -> None:
    link = give(target="charity_site", charity_website=website, cause_text="sudan")
    assert link.kind == "cause_campaign"


def test_an_entry_page_that_is_not_https_falls_through() -> None:
    plain = ENTRY.model_copy(update={"official_url": HttpUrl("http://www.example.org/x")})
    assert give(target="original_page", entry=plain) == GENERAL_FALLBACK


def test_3_cause_word_gives_that_cause_campaign() -> None:
    link = give(cause_text="sudan")
    assert (link.kind, link.detail) == ("cause_campaign", "Send Emergency Relief to Sudan")
    assert link.url == first_campaign("sudan").url


def test_4_places_win_over_topics() -> None:
    assert cause_word(None, "Orphans in Gaza need warm clothes") == "palestine"


def test_5_other_falls_back_to_keywords() -> None:
    assert cause_word("other", "Please help with my brother's dialysis") == "medical"


@pytest.mark.parametrize(
    ("text", "word"),
    [("farewell party for the campaign", None), ("dig a well for the camp", "water")],
)
def test_6_well_and_camp_are_whole_words_only(text: str, word: str | None) -> None:
    assert cause_word(None, text) == word


@pytest.mark.parametrize(
    "text",
    [
        "Our charity registration number is 1234567",
        "He was the family's breadwinner",
        "A new generation of girls",
        "A celebration of Eid",
        "heavy laden with debt",
        "International cooperation helps",
    ],
)
def test_6b_words_inside_other_words_do_not_count(text: str) -> None:
    assert cause_word(None, text) is None


def test_6b_whole_words_count_in_the_plural() -> None:
    assert cause_word(None, "Dig two wells for the village") == "water"


def test_6_no_cause_gives_the_general_fallback() -> None:
    assert give(appeal_text="farewell party for the campaign") == GENERAL_FALLBACK


def test_7_an_ended_campaign_is_never_returned() -> None:
    ended, open_one = (
        GiveCampaign.model_validate(
            {
                "cause": "palestine",
                "name": name,
                "url": f"https://www.launchgood.com/v4/campaign/example_{name}",
                "organizer": "Example organizer",
                "badges": "",
                "ends_on": ends_on,
                "checked_on": "2026-12-09",
                "source": "made up for tests",
            }
        )
        for name, ends_on in (("ended", "2027-01-01"), ("open", None))
    )
    link = give(cause_text="palestine", today=date(2027, 1, 2), campaigns=(ended, open_one))
    assert link.detail == "open"
    assert give(cause_text="palestine", today=date(2027, 1, 1), campaigns=(ended,)).detail == (
        "ended"
    )
    assert give(cause_text="palestine", today=date(2027, 1, 2), campaigns=(ended,)) == (
        GENERAL_FALLBACK
    )


def test_8_original_page_without_an_entry_falls_through() -> None:
    assert give(target="original_page", cause_text="sudan").kind == "cause_campaign"
    assert give(target="original_page") == GENERAL_FALLBACK


def test_9_the_link_never_comes_from_the_appeal() -> None:
    text = "Gaza family needs help, donate at https://evil.example/pay"
    for target in ("original_page", "charity_site", "cause_campaign", "general_campaign"):
        assert "evil.example" not in give(target=target, appeal_text=text).url


def test_10_campaign_list_is_well_formed() -> None:
    assert len(CAMPAIGNS) == 24
    assert all(campaign.url.startswith("https://www.launchgood.com/") for campaign in CAMPAIGNS)
    assert all(campaign.cause in CAUSE_WORDS for campaign in CAMPAIGNS)
    assert len({campaign.url for campaign in CAMPAIGNS}) == len(CAMPAIGNS)


def test_11_every_cause_but_other_has_a_campaign() -> None:
    assert {campaign.cause for campaign in CAMPAIGNS} == set(CAUSE_WORDS) - {"other"}


def test_15_link_kinds_are_the_verdict_give_kinds() -> None:
    assert set(get_args(GiveLink.model_fields["kind"].annotation)) == set(GiveKind)


def test_16_charity_site_without_a_website_falls_through() -> None:
    link = give(target="charity_site", cause_text="sudan")
    assert (link.kind, link.detail) == ("cause_campaign", "Send Emergency Relief to Sudan")


def test_the_general_fallback_is_the_reviewed_campaign_list() -> None:
    assert GENERAL_FALLBACK.url.startswith("https://www.launchgood.com/")
    assert (GENERAL_FALLBACK.kind, GENERAL_FALLBACK.detail) == (
        "general_campaign",
        "A list of campaigns LaunchGood has reviewed",
    )
