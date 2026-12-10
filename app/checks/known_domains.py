"""The domains C4 trusts: the platforms the normaliser knows, charities, and registry entries.

Spec: planner A section 4, "Known domains".
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import tldextract

from app.extract.normalize import CAMPAIGN_HOSTS, PAYMENT_HOSTS
from app.registry.models import RegistryEntry

CHARITY_DOMAINS = (
    "islamic-relief.org",
    "islamic-relief.org.uk",
    "irusa.org",
    "pcrf.net",
    "unrwa.org",
    "msf.org",
    "doctorswithoutborders.org",
    "icrc.org",
    "redcross.org",
    "unicef.org",
    "savethechildren.org",
    "muslimhands.org.uk",
    "pennyappeal.org",
    "humanappeal.org.uk",
    "hhrd.org",
    "icnarelief.org",
    "zakat.org",
    "mercyusa.org",
    # The same charities' country and international sites, each opened before it was added.
    "redcross.org.uk",
    "unicef.org.uk",
    "unicefusa.org",
    "savethechildren.org.uk",
    "savethechildren.net",
    "msf.fr",
    "msf.org.uk",
    "doctorswithoutborders.ca",
    "muslimhands.org",
    "pennyappealusa.org",
    "humanappealusa.org",
    "islamicreliefcanada.org",
)
# GoFundMe's country front doors, each a 301 to a gofundme.com page when checked. They are not
# campaign hosts, so C3 keys stay as they are. Parked or unanswered ones stay lookalikes.
GOFUNDME_COUNTRY_DOMAINS = (
    "gofundme.co.uk",
    "gofundme.com.au",
    "gofundme.ie",
    "gofundme.de",
    "gofundme.fr",
    "gofundme.it",
    "gofundme.nl",
    "gofundme.be",
    "gofundme.at",
    "gofundme.ch",
    "gofundme.pt",
    "gofundme.mx",
    "gofundme.us",
)
PLATFORM_DOMAINS = (
    *CAMPAIGN_HOSTS,
    *PAYMENT_HOSTS,
    *GOFUNDME_COUNTRY_DOMAINS,
    "gofund.me",
    "gofundraise.com.au",
)

# The bundled suffix list only: no download and no cache file at start up.
_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


@dataclass(frozen=True)
class HostParts:
    subdomain: str
    label: str
    domain: str

    @property
    def suffix(self) -> str:
        return self.domain.removeprefix(f"{self.label}.")


@dataclass(frozen=True)
class KnownDomains:
    domains: frozenset[str]
    by_label: Mapping[str, str]
    platforms: frozenset[str] = frozenset(PLATFORM_DOMAINS)


def host_parts(host: str) -> HostParts:
    """A made up or reserved ending (.example, .test) counts as the suffix, so the platform name
    in gofundme-help.example stays in the label instead of hiding in a subdomain."""
    host = host.lower().rstrip(".")
    parts = _EXTRACT(host)
    if parts.ipv4 or ":" in host:
        return HostParts("", host, host)
    if parts.suffix:
        return HostParts(parts.subdomain, parts.domain, f"{parts.domain}.{parts.suffix}")
    labels = host.split(".")
    if len(labels) < 2:
        return HostParts("", host, host)
    return HostParts(".".join(labels[:-2]), labels[-2], ".".join(labels[-2:]))


def known_domains(entries: Sequence[RegistryEntry]) -> KnownDomains:
    registry = (host_parts(entry.official_url.host or "").domain for entry in entries)
    domains = frozenset((*PLATFORM_DOMAINS, *CHARITY_DOMAINS, *registry))
    by_label: dict[str, str] = {}
    # A lookalike names the main site: msf.org before msf.fr.
    for domain in sorted(domains, key=lambda d: (host_parts(d).suffix not in ("com", "org"), d)):
        by_label.setdefault(host_parts(domain).label, domain)
    return KnownDomains(domains=domains, by_label=by_label)
