"""The card's payee rows, with the characters that differ marked (plan section 9.6).

Only two payees of the same kind are marked: two web addresses or two bank accounts (their last
four digits). Both sides are the masked displays the card already shows (E44), so nothing here
sees a full number. Case is ignored when comparing and kept when showing: the pieces are slices
of the text as given. Whether the payees differ is the verdict's call, not this module's.
"""

import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit

Piece = tuple[str, bool]
_BANK = re.compile(r"a bank account ending \d{4}")
_WEB = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/\S*)?")
# In an address a shared run shorter than this is chance (the n in net and fund), not a match.
_MIN_WEB_RUN = 3


def shown_address(url: str) -> str:
    """A web address as the rows show it: the host and path, with no scheme."""
    parts = urlsplit(url)
    return f"{parts.hostname}{parts.path}"


def payee_rows(appeal: str, verified: str) -> tuple[list[Piece], list[Piece]]:
    """The appeal's pieces and the verified fundraiser's pieces, each joining to its input."""
    left, right = appeal.lower(), verified.lower()
    plain = [(appeal, False)], [(verified, False)]
    if len(left) != len(appeal) or len(right) != len(verified):
        return plain
    if _BANK.fullmatch(left) and _BANK.fullmatch(right):
        return _marked(appeal, verified, min_run=1)
    if _WEB.fullmatch(left) and _WEB.fullmatch(right):
        return _web_rows(appeal, verified)
    return plain


def _web_rows(appeal: str, verified: str) -> tuple[list[Piece], list[Piece]]:
    """An appeal that gives only a site's name was never compared by path, so the verified
    fundraiser's path stays unmarked."""
    site, _, path = appeal.partition("/")
    if path:
        return _marked(appeal, verified, min_run=_MIN_WEB_RUN)
    own_site = verified.partition("/")[0]
    pieces, own_pieces = _marked(site, own_site, min_run=_MIN_WEB_RUN)
    _add(pieces, appeal[len(site) :], False)
    _add(own_pieces, verified[len(own_site) :], False)
    return pieces, own_pieces


def _marked(appeal: str, verified: str, *, min_run: int) -> tuple[list[Piece], list[Piece]]:
    pieces_left: list[Piece] = []
    pieces_right: list[Piece] = []
    matcher = SequenceMatcher(None, appeal.lower(), verified.lower(), autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        differs = tag != "equal" or i2 - i1 < min_run
        _add(pieces_left, appeal[i1:i2], differs)
        _add(pieces_right, verified[j1:j2], differs)
    return pieces_left, pieces_right


def _add(pieces: list[Piece], text: str, differs: bool) -> None:
    """Append text, joined to the last piece when both are marked the same way."""
    if not text:
        return
    if pieces and pieces[-1][1] == differs:
        pieces[-1] = (pieces[-1][0] + text, differs)
    else:
        pieces.append((text, differs))
