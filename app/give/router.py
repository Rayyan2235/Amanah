"""Give safely: every result ends with a checked place to give. Planner B section 3.

The link never comes from the appeal: it is a registry page, a charity register's website or a
campaign from the hand picked list.
"""

import re
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from app.give.campaigns import CauseWord, GiveCampaign, load_campaigns
from app.registry.models import RegistryEntry


class GiveLink(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    kind: Literal["original_page", "charity_site", "cause_campaign", "general_campaign"]
    detail: str


GENERAL_FALLBACK = GiveLink(
    url="https://www.launchgood.com/v4/zakat",
    kind="general_campaign",
    detail="A list of campaigns LaunchGood has reviewed",
)
# Places first, then topics: the first hit wins. Words that hide inside other words
# (registration, breadwinner, laden, cooperation) match whole, with an optional plural.
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
# Labels never start or end with a hyphen, and the last one has a letter, so no IP address.
_HOSTNAME = re.compile(rf"(?:{_LABEL}\.)+(?=[a-z0-9-]*[a-z]){_LABEL}")
_KEYWORDS: tuple[tuple[CauseWord, str], ...] = (
    ("palestine", r"gaza|palestin|west bank|rafah|khan younis"),
    ("sudan", r"sudan|darfur|khartoum|el fasher"),
    ("yemen", r"yemen|sanaa|\baden\b"),
    ("syria", r"syria|idlib|aleppo"),
    ("lebanon", r"lebanon|beirut"),
    ("afghanistan", r"afghanistan|afghan|kabul"),
    ("rohingya", r"rohingya|cox's bazar"),
    ("medical", r"surgery|hospital|cancer|treatment|medical|\boperations?\b|dialysis|medicine"),
    ("orphans", r"orphan"),
    ("water", r"water|\bwells?\b"),
    ("food", r"food|meal|iftar|\bbreads?\b|hunger|\brations?\b"),
    ("education", r"school|tuition|education|student"),
    ("masjid", r"masjid|mosque"),
    ("refugees", r"refugee|displaced|\bcamps?\b"),
    ("disaster", r"flood|earthquake|cyclone|hurricane|wildfire"),
)


def route(
    *,
    target: str,
    entry: RegistryEntry | None,
    charity_website: str | None,
    cause_text: str | None,
    appeal_text: str,
    today: date,
    campaigns: tuple[GiveCampaign, ...] | None = None,
) -> GiveLink:
    """The first rule that applies wins; a missing input falls through, never to no link."""
    if target == "original_page" and entry is not None and entry.official_url.scheme == "https":
        url = str(entry.official_url)
        return GiveLink(url=url, kind="original_page", detail=_bare_host(url))
    host = _host(charity_website) if target == "charity_site" else None
    if host:
        return GiveLink(url=f"https://{host}", kind="charity_site", detail=host)
    word = cause_word(cause_text, appeal_text)
    for campaign in load_campaigns() if campaigns is None else campaigns:
        if campaign.cause == word and campaign.active_on(today):
            return GiveLink(url=campaign.url, kind="cause_campaign", detail=campaign.name)
    return GENERAL_FALLBACK


def cause_word(cause_text: str | None, appeal_text: str) -> CauseWord | None:
    for word, _ in _KEYWORDS:
        if cause_text == word:
            return word
    for text in (cause_text or "", appeal_text):
        lowered = text.lower()
        for word, pattern in _KEYWORDS:
            if re.search(pattern, lowered):
                return word
    return None


def _host(website: str | None) -> str | None:
    """The register's website as a plain host name, or None when it is not one."""
    if not website:
        return None
    host = urlsplit(website if "://" in website else f"https://{website}").hostname
    return host if host and _HOSTNAME.fullmatch(host) else None


def _bare_host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")
