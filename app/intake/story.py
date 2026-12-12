"""What the home page's story reads from data (plan 12.6): its two addresses, its photo and the
headline it ends on. The rest of its words are in templates/story.html."""

import re
from dataclasses import dataclass
from datetime import date

from app.intake.compare import Piece, payee_rows, shown_address
from app.registry.models import RegistryEntry
from app.verdict import (
    Decision,
    GiveKind,
    GiveTarget,
    MatchSource,
    Reason,
    ReasonKey,
    VerdictCode,
    render,
)

_LINK = re.compile(r"https://\S+")


@dataclass(frozen=True)
class Photo:
    src: str
    credit: str


# The stand in until the hand pump photo is approved. This does not merge with it (plan 12.6).
PHOTO = Photo("/registry-images/demo-water-well/0", "Stand in picture, made for Amanah")


@dataclass(frozen=True)
class Story:
    photo: Photo
    appeal: str
    original: str
    appeal_pieces: list[Piece]
    original_pieces: list[Piece]
    headline: str


def tell_story(appeal_text: str, entry: RegistryEntry) -> Story:
    """The copy example's link against the entry's own page, marked as the card marks them."""
    link = _LINK.search(appeal_text)
    if link is None:
        raise ValueError("the copy example has no link")
    appeal, original = shown_address(link[0]), shown_address(str(entry.official_url))
    appeal_pieces, original_pieces = payee_rows(appeal, original)
    return Story(PHOTO, appeal, original, appeal_pieces, original_pieces, _headline(entry))


def _headline(entry: RegistryEntry) -> str:
    """What the copy example is told: its photo matches, and its link goes somewhere else."""
    copied = Decision(
        code=VerdictCode.COPY_DIFFERENT_PAYEE,
        entry_id=entry.id,
        source=MatchSource.PHOTO,
        reasons=(Reason(key=ReasonKey.LINK_UNCHECKED_PLAIN),),
        give_target=GiveTarget.ORIGINAL_PAGE,
        charity_website=None,
    )
    return render(
        copied,
        entry=entry,
        give_kind=GiveKind.ORIGINAL_PAGE,
        give_detail="",
        checked_on=date.min,
    ).headline
