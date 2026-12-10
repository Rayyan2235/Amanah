"""Open every give safely link and save what each one answered (E33, T4.5 freeze check).

Run by hand, never in the gate, because it reaches the real sites:

    uv run python eval/check_give_links.py

It reads the cause map (app/give/data/campaigns.json), the general fallback and the official
page of every registry entry, fetches each through the same guarded client the checks use, and
writes the answers to .verify/give-links/<date>.json, next to the verify-amanah proof. It exits
1 if any link did not answer 200 at the same page, so the freeze waits until each one is fixed,
replaced or opened by hand in a browser. A link that redirects elsewhere is "moved": an ended
campaign often redirects to a search or home page that answers 200. A 403 usually means the site
refuses scripts; open it by hand and never try to get past that protection. A 200 can still be a
"campaign ended" page, so the browser pass at the freeze still reads each page.
"""

import asyncio
import json
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from app.give.campaigns import load_campaigns
from app.give.router import GENERAL_FALLBACK
from app.registry.loader import RESERVED_DOMAINS, load_registry
from app.shared.http import FetchError, HttpClient, PublicHttp

OUTPUT_DIR = Path(__file__).parents[1] / ".verify" / "give-links"
AT_ONCE = 4
OPEN_BY_HAND = (
    "403 usually means the site refuses scripts, not that the page is gone. Open each one by "
    "hand in a browser; do not try to get past the protection."
)


@dataclass(frozen=True)
class GiveLinkSource:
    """One link give safely can send a donor to, and where it comes from."""

    source: str
    name: str
    url: str


@dataclass(frozen=True)
class LinkStatus:
    source: str
    name: str
    url: str
    status: int | None
    final_url: str | None
    error: str | None

    @property
    def outcome(self) -> str:
        if self.error is not None:
            return "unreachable"
        if self.status == 200 and not same_page(self.url, self.final_url or ""):
            return "moved"
        if self.status == 200:
            return "ok"
        return "refused_script" if self.status == 403 else "failed"

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


def same_page(url: str, final_url: str) -> bool:
    """The same host and path, ignoring the scheme, a leading www., a trailing slash and case.

    GoFundMe answers a lower case slug at its mixed case address, which is still the same page.
    """

    def page(address: str) -> tuple[str, str]:
        parts = urlsplit(address)
        host = (parts.hostname or "").lower().removeprefix("www.")
        return host, parts.path.rstrip("/").lower()

    return page(url) == page(final_url)


def on_reserved_domain(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == domain or host.endswith(f".{domain}") for domain in RESERVED_DOMAINS)


def give_links() -> list[GiveLinkSource]:
    """Every link give safely can open: campaigns, the fallback and registry official pages.

    Registry pages are only opened by give safely over https (router.route), so those are the
    ones listed. Demo entries on reserved example domains are left out: they never go live.
    """
    links = [GiveLinkSource(f"cause:{c.cause}", c.name, c.url) for c in load_campaigns()]
    links.append(GiveLinkSource("general_fallback", GENERAL_FALLBACK.detail, GENERAL_FALLBACK.url))
    for entry in load_registry():
        url = str(entry.official_url)
        if entry.official_url.scheme == "https" and not on_reserved_domain(url):
            links.append(GiveLinkSource(f"registry:{entry.id}", entry.name, url))
    return links


async def check_links(links: Iterable[GiveLinkSource], http: HttpClient) -> list[LinkStatus]:
    gate = asyncio.Semaphore(AT_ONCE)

    async def check(link: GiveLinkSource) -> LinkStatus:
        async with gate:
            try:
                result = await http.fetch_public(link.url)
            except FetchError as error:
                return LinkStatus(link.source, link.name, link.url, None, None, str(error))
        return LinkStatus(link.source, link.name, link.url, result.status, result.url, None)

    return list(await asyncio.gather(*(check(link) for link in links)))


def report(statuses: list[LinkStatus], checked_at: datetime, output_dir: Path) -> int:
    """Save the answers to a dated JSON file, print the failures and return the exit code."""
    failing = [status for status in statuses if not status.ok]
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{checked_at:%Y-%m-%d}.json"
    record = {
        "checked_at": checked_at.isoformat(timespec="seconds"),
        "links": len(statuses),
        "failing": len(failing),
        "statuses": [
            asdict(status) | {"ok": status.ok, "outcome": status.outcome} for status in statuses
        ],
    }
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    out = sys.stdout
    out.write(f"{len(statuses) - len(failing)} of {len(statuses)} give safely links answered 200\n")
    for status in failing:
        answer = status.error or f"{status.status} at {status.final_url}"
        out.write(f"{status.outcome}: {status.source}: {status.url}: {answer}\n")
    if any(status.outcome == "refused_script" for status in failing):
        out.write(OPEN_BY_HAND + "\n")
    out.write(f"saved {path}\n")
    return 1 if failing else 0


def main() -> int:
    http = PublicHttp(timeout_s=10.0, max_bytes=64_000)
    statuses = asyncio.run(check_links(give_links(), http))
    return report(statuses, datetime.now(UTC), OUTPUT_DIR)


if __name__ == "__main__":
    sys.exit(main())
