"""C5: look up a charity number on the Charity Commission register (plan section 7, T2.4).

England and Wales only. The number is read from the text by a regex, never from the LLM. Two
pages are fetched: the search results (to find the exact number's row and its organisation
number) and the contact page (for the website the register lists).
"""

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit

from app.checks.known_domains import host_parts
from app.checks.link import payment_links
from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.extract.schema import Extracted, PayeeKind
from app.shared.http import BlockedAddress, FetchError, FetchResult, HttpClient

REGISTER_HOST = "register-of-charities.charitycommission.gov.uk"
REGISTER_NAME = "Charity Commission register for England and Wales"
REGISTER_MAX_BYTES = 512 * 1024
_SEARCH = f"https://{REGISTER_HOST}/en/charity-search/-/results/page/1/delta/20/keywords/{{}}"
_CONTACT = f"https://{REGISTER_HOST}/en/charity-search/-/charity-details/{{}}/contact-information"
_NOT_THE_CHARITY = ("gov.uk", "nationalarchives.gov.uk", "smartsurvey.co.uk")
_LINK_PAYEES = (PayeeKind.CAMPAIGN_URL, PayeeKind.PAYPAL)

# "registered charity", "charity registered", "charity registration", "charity commission", or
# "charity" straight before number, no or reg ("our charity, number one" is not a label).
_LABEL = (
    r"(?:registered\s+charity|charity\s+regist(?:ered|ration)|charity\s+commission"
    r"|charity\s+(?:number|no|reg)\b\.?)"
)
# Up to 6 words may sit between the label and the number ("in England and Wales no"), but only
# words that name the register: "a registered charity and have helped 1234567 people" gives no
# number. A full stop ends the gap, so a number in the next sentence is never read either.
_SEP = r"[\s,:;()#&'-]+"
_GAP_WORDS = (
    r"in|the|uk|england|and|wales|no\.|no|nr|number|reg|registration|registered|under|with"
    r"|charity|commission|is|our"
)
_GAP = rf"(?:{_SEP}(?:{_GAP_WORDS})\b\.?){{0,6}}?"
_NUMBER = re.compile(rf"\b{_LABEL}{_GAP}(?:{_SEP}|(?<=\.))(\d{{6,7}})(?!\w)", re.IGNORECASE)
_ORGANISATION = re.compile(r"/charity-details/(\d+)")

REASONS = {
    "no_number": "The appeal gives no charity number.",
    "not_found": "Charity number {number} is not on the Charity Commission register.",
    "matched": (
        "{name} is on the Charity Commission register, number {number}, and the link goes to"
        " the website the register lists."
    ),
    "site_different": (
        "{name} is on the Charity Commission register, but we could not match the payment"
        " details here to the website it lists."
    ),
    "unreachable": "We could not check the charity register.",
}


class RegisterUnreadable(Exception):
    """The register answered, but not with the page we expect: fail closed (E47)."""


class RegisterHttp:
    """The larger read cap for the register, scoped to its one host (E21)."""

    def __init__(self, inner: HttpClient) -> None:
        self._inner = inner

    async def fetch_public(self, url: str) -> FetchResult:
        if urlsplit(url).hostname != REGISTER_HOST or not url.startswith("https://"):
            raise BlockedAddress(f"the register client fetches only {REGISTER_HOST}")
        result = await self._inner.fetch_public(url)
        if any(urlsplit(hop).hostname != REGISTER_HOST for hop in result.hops):
            raise BlockedAddress(f"a redirect left {REGISTER_HOST}")
        return result


@dataclass(frozen=True)
class RegisterRow:
    number: str
    name: str
    organisation: str
    status: str


def find_number(text: str) -> tuple[str | None, int]:
    """The first charity number after a label, and how many different ones the text gives."""
    numbers = list(dict.fromkeys(match.group(1) for match in _NUMBER.finditer(text)))
    return (numbers[0] if numbers else None), len(numbers)


def parse_search(page: str) -> list[RegisterRow]:
    """Rows of the results table. Raises RegisterUnreadable when there is no table at all."""
    parser = _SearchParser()
    parser.feed(page)
    if not parser.saw_table:
        raise RegisterUnreadable("no results table")
    rows: list[RegisterRow] = []
    for cells, href in parser.rows:
        organisation = _ORGANISATION.search(href or "")
        if len(cells) >= 3 and organisation:
            rows.append(RegisterRow(cells[0], cells[1], organisation.group(1), cells[2]))
    return rows


def parse_contact(page: str, number: str) -> str | None:
    """The website the register lists, or None. Raises RegisterUnreadable for another charity."""
    parser = _ContactParser()
    parser.feed(page)
    if not re.search(rf"-\s*{number}\s*$", parser.title.strip()):
        raise RegisterUnreadable("the contact page is for another charity")
    sites = {
        href
        for href in parser.hrefs
        if urlsplit(href).scheme in ("http", "https") and not _register_own(href)
    }
    return sites.pop() if len(sites) == 1 else None


async def check_charity(extracted: Extracted, http: HttpClient) -> Signal:
    number, numbers_found = find_number(extracted.text)
    if number is None:
        evidence: dict[str, EvidenceValue] = {"no_input_reason": "no_number"}
        return _signal(Outcome.NO_INPUT, REASONS["no_number"], evidence)
    base: dict[str, EvidenceValue] = {
        "number": number,
        "register_name": REGISTER_NAME,
        "numbers_found": numbers_found,
    }
    try:
        row = await _row(http, number)
        if row is None or not _registered(row):
            evidence = base | {"registered": False}
            return _signal(
                Outcome.NOT_MATCHED, REASONS["not_found"].format(number=number), evidence
            )
        website = parse_contact(await _page(http, _CONTACT.format(row.organisation)), number)
    except (FetchError, RegisterUnreadable):
        return _signal(Outcome.TIMED_OUT, REASONS["unreachable"], {"error": "register_unreachable"})
    return _compare(extracted, row, website, base)


def _compare(
    extracted: Extracted, row: RegisterRow, website: str | None, base: dict[str, EvidenceValue]
) -> Signal:
    links = payment_links(extracted)
    link_domains = [host_parts(urlsplit(_absolute(link)).hostname or "").domain for link in links]
    site_domain = host_parts(urlsplit(website).hostname or "").domain if website else None
    # A PayPal email is a link payee with no link, so it never reaches link_domains: it counts
    # as another payee, or a stranger's PayPal next to the charity's own site would match.
    other_payee = any(
        payee.kind not in _LINK_PAYEES or payee.raw not in links for payee in extracted.payees
    )
    site_matched = bool(
        site_domain
        and link_domains
        and not other_payee
        and all(domain == site_domain for domain in link_domains)
    )
    name = row.name.title()
    evidence = base | {
        "registered": True,
        "charity_name": name,
        "organisation_number": row.organisation,
        "website": website,
        "link_domains": " ".join(dict.fromkeys(link_domains)),
        "site_matched": site_matched,
    }
    key = "matched" if site_matched else "site_different"
    outcome = Outcome.MATCHED if site_matched else Outcome.NOT_MATCHED
    return _signal(outcome, REASONS[key].format(name=name, number=row.number), evidence)


async def _row(http: HttpClient, number: str) -> RegisterRow | None:
    """The row whose number cell is exactly the number: a keyword search also finds mentions."""
    rows = parse_search(await _page(http, _SEARCH.format(number)))
    return next((row for row in rows if row.number == number), None)


def _registered(row: RegisterRow | None) -> bool:
    """Only a row that says Registered counts: a removed charity is not on the register."""
    return row is not None and row.status.casefold() == "registered"


async def _page(http: HttpClient, url: str) -> str:
    result = await http.fetch_public(url)
    if result.status != 200:
        raise RegisterUnreadable(f"the register answered {result.status}")
    return result.body.decode("utf-8", errors="replace")


def _register_own(href: str) -> bool:
    host = urlsplit(href).hostname or ""
    return any(host == own or host.endswith("." + own) for own in _NOT_THE_CHARITY)


def _absolute(link: str) -> str:
    return link if "://" in link else f"https://{link}"


def _signal(outcome: Outcome, reason: str, evidence: dict[str, EvidenceValue]) -> Signal:
    return Signal(check=CheckName.CHARITY, outcome=outcome, reason=reason, evidence=evidence)


class _SearchParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.saw_table = False
        self.rows: list[tuple[list[str], str | None]] = []
        self._in_table = False
        self._cells: list[str] | None = None
        self._href: str | None = None
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table" and "govuk-table" in (dict(attrs).get("class") or ""):
            self.saw_table = self._in_table = True
        elif self._in_table and tag == "tr":
            self._cells, self._href = [], None
        elif self._cells is not None and tag == "td":
            self._text = []
        elif self._text is not None and tag == "a" and self._href is None:
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self._in_table = False
        elif tag == "td" and self._cells is not None and self._text is not None:
            self._cells.append(" ".join("".join(self._text).split()))
            self._text = None
        elif tag == "tr" and self._cells is not None:
            if any(self._cells):
                self.rows.append((self._cells, self._href))
            self._cells = None

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)


class _ContactParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.hrefs: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "a" and (href := dict(attrs).get("href")):
            self.hrefs.append(href.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
