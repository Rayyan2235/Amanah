"""C4: where do the appeal's links go? Planner A section 4.

The lookalike rules are pure. Fetching goes only through the HttpClient passed in (E21, E27).
"""

import asyncio
import html
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from rapidfuzz.distance import DamerauLevenshtein

from app.checks.known_domains import HostParts, KnownDomains, host_parts, known_domains
from app.checks.signals import CheckName, EvidenceValue, LinkFinding, Outcome, Signal
from app.extract.normalize import SHORTENER_HOSTS, normalize_payee
from app.extract.schema import Extracted, PayeeKind
from app.registry.models import RegistryEntry
from app.shared.http import BlockedAddress, FetchError, HttpClient

MAX_LINKS = 5
_FETCHED = (LinkFinding.SHORTENER, LinkFinding.KNOWN, LinkFinding.UNKNOWN_DOMAIN)
_HOP_FINDINGS = (LinkFinding.LOOKALIKE_DOMAIN, LinkFinding.BAD_SCHEME)
_SCHEME_ONLY = re.compile(r"^([a-z][a-z0-9+-]*):(?!\d)", re.IGNORECASE)
_LINKISH = re.compile(r"^(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?#:]|$)", re.IGNORECASE)
_ASCII_CONFUSABLES = (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"), ("5", "s"))
_CONFUSABLES = str.maketrans("аеорсухіјԁɡοα", "aeopcyxijdgoa")
# Ordinary words that are also known labels: "cash-for-books" imitates nobody.
_COMMON_WORDS = frozenset({"cash", "zakat"})
# Real sites one letter away from a known label: keto.com is not imitating ketto.org.
_NO_EDIT_DISTANCE = frozenset({"ketto"})
# A charity's own country sites (redcross.org.uk, unicefusa.org) are not lookalikes of it.
_COUNTRY_SUFFIX = re.compile(r"(?:(?:org|co|com)\.)?[a-z]{2}")
_COUNTRY_WORDS = frozenset({"usa", "us", "uk", "canada", "ca", "australia", "au"})
_MIN_MISSING_BODY = 512
_MAX_TITLE = 200
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_OG_IMAGE = re.compile(
    r"<meta\s[^>]*?(?:property=[\"']og:image[\"'][^>]*?content=[\"']([^\"']+)"
    r"|content=[\"']([^\"']+)[\"'][^>]*?property=[\"']og:image)",
    re.IGNORECASE,
)
_REASONS = {
    LinkFinding.LOOKALIKE_DOMAIN: (
        "A link looks like {lookalike_of} but is a different site ({domain})."
    ),
    LinkFinding.BAD_SCHEME: "A link is not a web address.",
    LinkFinding.BLOCKED_ADDRESS: "A link points at an address we never fetch from.",
    LinkFinding.PAGE_MISSING: "A link points to a page that no longer exists.",
    LinkFinding.SHORTENER: "A shortened link could not be followed.",
    LinkFinding.FETCH_FAILED: "A link could not be opened when we checked.",
    LinkFinding.UNKNOWN_DOMAIN: "The links go to sites we do not know.",
    LinkFinding.KNOWN: "The links go to known sites, but not to a verified fundraiser's page.",
    LinkFinding.ENTRY_PAGE: "The link goes to the verified fundraiser's own page.",
}


@dataclass(frozen=True)
class DomainFinding:
    finding: LinkFinding
    domain: str | None = None
    lookalike_of: str | None = None
    rule: str | None = None


@dataclass(frozen=True)
class _LinkResult:
    where: DomainFinding
    entry_id: str | None = None
    final_url: str | None = None
    page_title: str | None = None
    og_image: str | None = None
    shortener_resolved: bool = False


def classify_domain(url: str, known: KnownDomains) -> DomainFinding:
    """Planner A's ten rules in order; the first that fires wins."""
    scheme, host = _scheme_and_host(url)
    if scheme not in ("http", "https") or not host:
        return DomainFinding(LinkFinding.BAD_SCHEME)
    parts = host_parts(host)
    if parts.domain in known.domains:
        return DomainFinding(LinkFinding.KNOWN, parts.domain)
    lookalike = _lookalike(host, parts, known)
    if lookalike is not None:
        rule, original = lookalike
        return DomainFinding(LinkFinding.LOOKALIKE_DOMAIN, parts.domain, original, rule)
    if parts.domain in SHORTENER_HOSTS:
        return DomainFinding(LinkFinding.SHORTENER, parts.domain)
    return DomainFinding(LinkFinding.UNKNOWN_DOMAIN, parts.domain)


async def check_link(
    extracted: Extracted, entries: Sequence[RegistryEntry], http: HttpClient
) -> Signal:
    links = payment_links(extracted)
    if not links:
        return _signal(Outcome.NO_INPUT, None, "The appeal has no links.", {"finding": None})

    known = known_domains(entries)
    entry_pages = {normalize_payee(str(entry.official_url)).key: entry.id for entry in entries}
    checked, skipped = links[:MAX_LINKS], links[MAX_LINKS:]
    fetched = await asyncio.gather(*(_check_one(url, known, entry_pages, http) for url in checked))
    # Links past the limit are not fetched, but their domains are still read, so a lookalike
    # cannot hide behind five good links, and an unopened link keeps the appeal from matching.
    results = [*fetched, *(_LinkResult(classify_domain(url, known)) for url in skipped)]
    order = list(LinkFinding)
    worst = min(results, key=lambda result: order.index(result.where.finding))
    entry_hits = [result for result in results if result.entry_id is not None]
    good = worst.where.finding in (LinkFinding.KNOWN, LinkFinding.ENTRY_PAGE)
    matched = bool(entry_hits) and not skipped and good
    chosen = entry_hits[0] if matched else worst
    where = chosen.where
    evidence: dict[str, EvidenceValue] = {
        "finding": where.finding,
        "worst_domain": where.domain,
        "links_checked": len(checked),
        "links_skipped": len(links) - len(checked),
        "domains": ", ".join(dict.fromkeys(filter(None, (_domain(url, known) for url in links)))),
        "lookalike_of": where.lookalike_of,
        "lookalike_rule": where.rule,
        "final_url": chosen.final_url,
        "page_title": chosen.page_title,
        "og_image": chosen.og_image,
        "shortener_resolved": chosen.shortener_resolved,
    }
    reason = _REASONS[where.finding].format(lookalike_of=where.lookalike_of, domain=where.domain)
    if matched:
        return _signal(Outcome.MATCHED, chosen.entry_id, reason, evidence)
    return _signal(Outcome.NOT_MATCHED, None, reason, evidence)


def payment_links(extracted: Extracted) -> list[str]:
    """The appeal's links and link payees; C5 compares the same set with the register."""
    payee_links = (
        payee.raw
        for payee in extracted.payees
        if payee.kind in (PayeeKind.CAMPAIGN_URL, PayeeKind.PAYPAL) and _LINKISH.match(payee.raw)
    )
    return list(dict.fromkeys((*extracted.links, *payee_links)))


def _scheme_and_host(url: str) -> tuple[str, str]:
    bare_scheme = _SCHEME_ONLY.match(url)
    if "://" not in url and bare_scheme:
        return bare_scheme.group(1).lower(), ""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    return parts.scheme.lower(), (parts.hostname or "")


def _domain(url: str, known: KnownDomains) -> str | None:
    return classify_domain(url, known).domain


def _lookalike(host: str, parts: HostParts, known: KnownDomains) -> tuple[str, str] | None:
    """Rules 3 to 8: the shapes copiers use to pass for a known site on a phone screen."""
    if not host.isascii() or any(label.startswith("xn--") for label in host.split(".")):
        decoded = host_parts(
            ".".join(map(_decode_punycode, host.split("."))).translate(_CONFUSABLES)
        )
        if decoded.domain in known.domains:
            return "punycode", decoded.domain
    labels = {
        label: domain for label, domain in known.by_label.items() if label not in _COMMON_WORDS
    }
    label = parts.label
    plain = label
    for confusable, letter in _ASCII_CONFUSABLES:
        plain = plain.replace(confusable, letter)
    if plain != label and plain in labels:
        return "confusable", labels[plain]
    if label in labels:
        if labels[label] in known.platforms or not _COUNTRY_SUFFIX.fullmatch(parts.suffix):
            return "same_label_other_suffix", labels[label]
    else:
        for known_label, domain in labels.items():
            limit = 1 if len(known_label) <= 8 else 2
            if (
                len(known_label) >= 5
                and known_label not in _NO_EDIT_DISTANCE
                and DamerauLevenshtein.distance(label, known_label) <= limit
            ):
                return "edit_distance", domain
        named = _named_label(label, labels, known.platforms)
        if named is not None:
            return "extra_words", named
    for sub_label in filter(None, parts.subdomain.split(".")):
        named = labels.get(sub_label) or _named_label(sub_label, labels, known.platforms)
        if named is not None:
            return "subdomain", named
    return None


def _named_label(label: str, labels: dict[str, str], platforms: frozenset[str]) -> str | None:
    """The longest known label inside this one; a charity's name plus only a country is its own."""
    joined = label.replace("-", "")
    named = [
        known
        for known in labels
        if known != label
        and (
            known in label.split("-")
            or (bare := known.replace("-", "")) == joined
            or (len(bare) >= 6 and bare in joined)
        )
    ]
    if not named:
        return None
    known = max(named, key=len)
    rest = joined.replace(known.replace("-", ""), "", 1)
    if rest in _COUNTRY_WORDS and labels[known] not in platforms:
        return None
    return labels[known]


def _decode_punycode(label: str) -> str:
    try:
        return label[4:].encode("ascii").decode("punycode") if label.startswith("xn--") else label
    except UnicodeError:
        return label


async def _check_one(
    url: str, known: KnownDomains, entry_pages: dict[str, str], http: HttpClient
) -> _LinkResult:
    first = classify_domain(url, known)
    if first.finding not in _FETCHED:
        return _LinkResult(first)
    shortener = first.finding is LinkFinding.SHORTENER
    target = url if "://" in url else f"https://{url}"
    try:
        page = await http.fetch_public(target)
    except BlockedAddress:
        return _LinkResult(replace(first, finding=LinkFinding.BLOCKED_ADDRESS))
    except FetchError:
        failed = LinkFinding.SHORTENER if shortener else LinkFinding.FETCH_FAILED
        return _LinkResult(replace(first, finding=failed))

    fetched = _LinkResult(first, final_url=page.url, shortener_resolved=shortener)
    for hop in (*page.hops[1:], page.url):
        hop_where = classify_domain(hop, known)
        if hop_where.finding in _HOP_FINDINGS:
            return replace(fetched, where=hop_where)
    platform_page = first.domain in known.platforms and bool(urlsplit(target).path.strip("/"))
    gone = page.status in (404, 410) and (platform_page or len(page.body) >= _MIN_MISSING_BODY)
    if gone or (platform_page and _lost_campaign(target, page.url)):
        return replace(fetched, where=replace(first, finding=LinkFinding.PAGE_MISSING))
    if not 200 <= page.status < 300:
        return replace(fetched, where=replace(first, finding=LinkFinding.FETCH_FAILED))
    final = classify_domain(page.url, known)
    entry_id = entry_pages.get(normalize_payee(page.url).key)
    if entry_id is not None:
        final = replace(final, finding=LinkFinding.ENTRY_PAGE)
    title, image = _page_facts(page.body)
    return replace(fetched, where=final, entry_id=entry_id, page_title=title, og_image=image)


def _lost_campaign(url: str, final_url: str) -> bool:
    """A platform sends a removed campaign to its home or search page instead of a 404."""
    before, after = normalize_payee(url), normalize_payee(final_url)
    return before.note != "not_a_payee" and after.note == "not_a_payee"


def _page_facts(body: bytes) -> tuple[str | None, str | None]:
    text = body.decode("utf-8", errors="replace")
    title = _TITLE.search(text)
    image = _OG_IMAGE.search(text)
    title_text = " ".join(html.unescape(title.group(1)).split())[:_MAX_TITLE] if title else None
    return title_text or None, (image.group(1) or image.group(2)) if image else None


def _signal(
    outcome: Outcome, entry_id: str | None, reason: str, evidence: dict[str, EvidenceValue]
) -> Signal:
    return Signal(
        check=CheckName.LINK, outcome=outcome, reason=reason, entry_id=entry_id, evidence=evidence
    )
