"""The card's payee rows, with the characters that differ marked (plan section 9.6).

Only two payees of the same kind are marked: two web addresses (host plus path) or two bank
accounts (their last four digits). Both sides are the masked displays the card already shows
(E44), so nothing here sees a full number. The template escapes every piece and puts a differing
one inside <mark>.
"""

import re
from difflib import SequenceMatcher

Piece = tuple[str, bool]
_BANK = re.compile(r"(a bank account ending )(\d{4})")
_WEB = re.compile(r"(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/\S*)?)")
# In an address a shared run shorter than this is chance (the n in net and fund), not a match.
_MIN_WEB_RUN = 3


def payee_rows(appeal: str, verified: str) -> tuple[list[Piece], list[Piece], bool]:
    """The appeal's pieces, the verified fundraiser's pieces, and whether the two differ."""
    left, right = appeal.lower(), verified.lower()
    bank_left, bank_right = _BANK.fullmatch(left), _BANK.fullmatch(right)
    if bank_left and bank_right:
        lead = [(bank_left[1], False)]
        marked_left, marked_right = _marked(bank_left[2], bank_right[2], min_run=1)
        return [*lead, *marked_left], [*lead, *marked_right], bank_left[2] != bank_right[2]
    web_left, web_right = _WEB.fullmatch(left.rstrip("/")), _WEB.fullmatch(right.rstrip("/"))
    if web_left and web_right:
        marked_left, marked_right = _marked(web_left[1], web_right[1], min_run=_MIN_WEB_RUN)
        return marked_left, marked_right, web_left[1] != web_right[1]
    return [(appeal, False)], [(verified, False)], left != right


def _marked(left: str, right: str, *, min_run: int) -> tuple[list[Piece], list[Piece]]:
    pieces_left: list[Piece] = []
    pieces_right: list[Piece] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        differs = tag != "equal" or i2 - i1 < min_run
        _add(pieces_left, left[i1:i2], differs)
        _add(pieces_right, right[j1:j2], differs)
    return pieces_left, pieces_right


def _add(pieces: list[Piece], text: str, differs: bool) -> None:
    """Append text, joined to the last piece when both are marked the same way."""
    if not text:
        return
    if pieces and pieces[-1][1] == differs:
        pieces[-1] = (pieces[-1][0] + text, differs)
    else:
        pieces.append((text, differs))
