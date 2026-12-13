"""What the home page's story reads from data (plan 12.6): its two addresses and its photo. Its
words are in the templates."""

import re
from dataclasses import dataclass

from app.intake.compare import Piece, payee_rows, shown_address
from app.registry.models import RegistryEntry

_LINK = re.compile(r"https://\S+")

# The demo fundraiser's own picture, so the story and the first example's result show the same one.
PHOTO = "/registry-images/demo-water-well/0"


@dataclass(frozen=True)
class Story:
    photo: str
    appeal: str
    original: str
    appeal_pieces: list[Piece]
    original_pieces: list[Piece]


def tell_story(appeal_text: str, entry: RegistryEntry) -> Story:
    """The copy example's link against the entry's own page, marked as the card marks them."""
    link = _LINK.search(appeal_text)
    if link is None:
        raise ValueError("the copy example has no link")
    appeal, original = shown_address(link[0]), shown_address(str(entry.official_url))
    appeal_pieces, original_pieces = payee_rows(appeal, original)
    return Story(PHOTO, appeal, original, appeal_pieces, original_pieces)
