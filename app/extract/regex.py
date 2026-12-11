"""Regex extractor: links, payment details and amounts. Plain code that never raises (D7)."""

import re
from collections.abc import Iterable

from app.extract.normalize import host_kind, names_platform, normalize_payee
from app.extract.schema import Extracted, Payee, PayeeKind

_INVISIBLE = {ord(c): None for c in "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"} | {
    ord(c): " " for c in "\u00a0\u202f"
}

_URL_CHAR = r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()+,;=%]"
_TLDS = "com|org|net|me|app|co|uk|io|info|ngo|charity|ly|gl|gd|at|be|us|ca|au|pk|ps|link|fund"
_LINK = re.compile(
    rf"https?://{_URL_CHAR}+"
    rf"|(?<![\w@.\-/$])(?:[a-z0-9-]+\.)+"
    rf"(?:[a-z]{{2,24}}/{_URL_CHAR}*|(?:{_TLDS})(?![\w@-])(?:[/?#]{_URL_CHAR}*)?)",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?'_~"

_DONATION_PATH = re.compile(r"donat|zakat|sadaq|fundrais", re.IGNORECASE)
_ARROW = r"\s*(?::|->|-|→|➡️?|👉)"
_READING = (
    "see|read|watch|learn|more|info|details|story|news|video|photos|update|follow|featured"
    "|reported|covered|article|press"
)
_GAP_WORD = rf"\s+(?!(?:{_READING})\b)\w[\w'-]*"
_GIVING_LABEL = re.compile(
    r"(?:\b(?:donate|give) (?:here|at|to|via|on)|\bsponsor (?:here|at|to|via)"
    r"|\bsend (?:to|via)|\bpay (?:here|to|via)|\bpayment link|\bdonation link"
    r"|\bto donate,? visit|\bsponsor(?:\s+\w[\w'-]*){1,6}?\s+via the link"
    r"|\bdonate(?=\s*:))\b"
    rf"(?:{_ARROW}(?:{_GAP_WORD}){{0,4}}|(?:{_GAP_WORD}){{0,4}}(?:{_ARROW})?)\s*$",
    re.IGNORECASE,
)

_EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_PHONE = r"\+?\d[\d\- ]{6,14}\d"
_BASE58 = "[a-km-zA-HJ-NP-Z1-9]"
_SORT_CODE = r"(?:(?<![\d-])(\d{2}-\d{2}-\d{2})|sort(?:\s*code)?\W{0,3}(\d{6}))(?![\d-])"
_SORT_CODE_LINES_APART = re.compile(
    r"sort(?:\s*code)?\W{0,3}(\d{2}-\d{2}-\d{2}|\d{6})(?![\d-])[^\n]*\n[^\n]*\n"
    r"[^\S\n]*(?:a/c|acc(?:ount)?)(?:\s*(?:no\.?|number))?\W{0,3}(\d{8})(?!\d)",
    re.IGNORECASE,
)
# Groups may be split by any run of whitespace, so an IBAN wrapped across lines is found whole.
_IBAN = re.compile(
    r"(?<!\w)[A-Z]{2}\d{2}(?:\s+|-)?[A-Z0-9]{4}(?:(?:\s+|-)?(?![A-Z]{4})[A-Z0-9]{4}){1,7}"
    r"(?:(?:\s+|-)?\d[A-Z0-9]{0,3})?(?!\w)",
    re.IGNORECASE,
)

# Order matters: each pattern blanks what it matched, so later ones cannot reread it.
# A pattern with a capture group yields that group; otherwise the whole match.
_PAYEE_PATTERNS: tuple[tuple[PayeeKind, re.Pattern[str]], ...] = (
    (
        PayeeKind.PAYPAL,
        re.compile(
            rf"paypal(?:[^\w\n]{{1,3}}[a-z]+){{0,3}}?[^\w\n]{{1,3}}({_EMAIL})", re.IGNORECASE
        ),
    ),
    (
        PayeeKind.OTHER,
        re.compile(
            rf"(?:zelle|jazz\s?cash|easy\s?paisa|bkash)\W{{0,3}}"
            rf"(?:(?:account|number|no)\.?\W{{0,3}})?({_EMAIL}|{_PHONE})",
            re.IGNORECASE,
        ),
    ),
    (PayeeKind.CRYPTO_WALLET, re.compile(r"(?<!\w)0x[a-fA-F0-9]{40}(?!\w)")),
    (
        PayeeKind.CRYPTO_WALLET,
        re.compile(r"(?<!\w)(?:0x[a-fA-F0-9]{2,}|bc1[a-zA-Z0-9]+)(?:\.{2,}|…)[a-zA-Z0-9]{2,}"),
    ),
    (
        PayeeKind.CRYPTO_WALLET,
        re.compile(r"(?<!\w)bc1[ac-hj-np-z02-9]{11,71}(?!\w)", re.IGNORECASE),
    ),
    (PayeeKind.CRYPTO_WALLET, re.compile(rf"(?<!\w)(?=\w*[A-Za-z])[13]{_BASE58}{{25,34}}(?!\w)")),
    (PayeeKind.CRYPTO_WALLET, re.compile(rf"(?<!\w)T{_BASE58}{{33}}(?!\w)")),
    (PayeeKind.BANK_ACCOUNT, _IBAN),
    (
        PayeeKind.BANK_ACCOUNT,
        re.compile(
            rf"{_SORT_CODE}(?:\s|[,;:/#.]|a/c|acc(?:ount)?|no|number){{1,8}}?(\d{{8}})(?!\d)",
            re.IGNORECASE,
        ),
    ),
    (PayeeKind.BANK_ACCOUNT, _SORT_CODE_LINES_APART),
    (
        PayeeKind.BANK_ACCOUNT,
        re.compile(
            r"\b(?:account|acct|acc|a/c)\s*(?:no\.?|number|num|#)?\s*[:\-]?\s*"
            r"(\d(?:[ \-]?\d){5,21})(?!\d)",
            re.IGNORECASE,
        ),
    ),
    (
        PayeeKind.CASHAPP,
        re.compile(r"cash\s?app\s*:\s*[A-Za-z][A-Za-z0-9_]{0,19}(?!\w)", re.IGNORECASE),
    ),
    (PayeeKind.VENMO, re.compile(r"venmo\s*:?\s*(@[A-Za-z0-9_\-]{4,30})(?![\w-])", re.IGNORECASE)),
    (PayeeKind.VENMO, re.compile(r"venmo\s*:\s*[A-Za-z0-9_\-]{5,30}(?![\w-])", re.IGNORECASE)),
    (PayeeKind.CASHAPP, re.compile(r"(?<![\w$/])\$[A-Za-z][A-Za-z0-9_]{0,19}(?!\w)")),
)

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_CODES = "USD|GBP|EUR|CAD|AUD|PKR|INR|AED|SAR|MYR"
_AMOUNT = re.compile(
    rf"[$£€]\s?(?:{_NUMBER})(?:\s?[kK]\b)?"
    rf"|\b(?:Rs\.?|{_CODES})\s?(?:{_NUMBER})"
    rf"|(?<![\d.,])(?:{_NUMBER})\s?(?:{_CODES}|dollars|pounds|euros)\b",
    re.IGNORECASE,
)


def extract_regex(text: str) -> Extracted:
    clean = text.translate(_INVISIBLE)
    links: list[tuple[int, str]] = []
    found: list[tuple[int, Payee]] = []
    link_spans: list[tuple[int, int]] = []

    for match in _LINK.finditer(clean):
        link = _trim_link(match.group())
        links.append((match.start(), link))
        link_spans.append((match.start(), match.end()))
        kind = _link_kind(link, _text_before(clean, match.start()))
        if kind is not None:
            found.append((match.start(), Payee(kind=kind, raw=link)))
    masked = _blank(clean, link_spans)

    for kind, pattern in _PAYEE_PATTERNS:
        spans: list[tuple[int, int]] = []
        for match in pattern.finditer(masked):
            start, end = _payee_span(match)
            raw = " ".join(masked[start:end].split())
            if pattern is _IBAN and not _plausible_iban(raw):
                continue
            if pattern is _SORT_CODE_LINES_APART:
                raw = " ".join(group for group in match.groups() if group)
            found.append((start, Payee(kind=kind, raw=raw)))
            spans.append((match.start(), match.end()))
        masked = _blank(masked, spans)

    return Extracted(
        text=text,
        links=_unique(link for _, link in sorted(links)),
        payees=_unique(payee for _, payee in sorted(found, key=lambda item: item[0])),
        amounts=_unique(" ".join(m.group().split()) for m in _AMOUNT.finditer(masked)),
    )


def _trim_link(link: str) -> str:
    while link and (link[-1] in _TRAILING or _unbalanced_close(link)):
        link = link[:-1]
    return link


def _unbalanced_close(link: str) -> bool:
    pairs = {")": "(", "]": "["}
    last = link[-1]
    return last in pairs and link.count(pairs[last]) < link.count(last)


def _text_before(text: str, start: int) -> str:
    """The line before a link, or the line above it when the link starts its own line."""
    line_start = text.rfind("\n", 0, start) + 1
    if text[line_start:start].strip() or line_start == 0:
        return text[line_start:start]
    return text[text.rfind("\n", 0, line_start - 1) + 1 : line_start - 1]


def _link_kind(link: str, line_before: str) -> PayeeKind | None:
    """Planner A's four rules: a payment or campaign host, a donation word in the path,
    a giving label just before the link, or a host dressed up as a platform."""
    rest = re.sub(r"^https?://", "", link, flags=re.IGNORECASE)
    host = re.split(r"[/?#:]", rest, maxsplit=1)[0].lower()
    kind = host_kind(host)
    if kind is not None:
        return None if normalize_payee(link).note == "not_a_payee" else kind
    if (
        _DONATION_PATH.search(rest[len(host) :])
        or _GIVING_LABEL.search(line_before)
        or names_platform(host)
    ):
        return PayeeKind.CAMPAIGN_URL
    return None


def _payee_span(match: re.Match[str]) -> tuple[int, int]:
    groups = [i for i in range(1, match.re.groups + 1) if match.group(i) is not None]
    if not groups:
        return match.start(), match.end()
    return match.start(groups[0]), match.end(groups[-1])


def _plausible_iban(raw: str) -> bool:
    compact = re.sub(r"[ \-]", "", raw)
    return 15 <= len(compact) <= 34 and sum(c.isdigit() for c in compact[4:]) >= 8


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def _unique[T](items: Iterable[T]) -> tuple[T, ...]:
    return tuple(dict.fromkeys(items))
