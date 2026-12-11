from collections.abc import Iterable, Iterator
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.registry.models import RegistryEntry

DATA_DIR = Path(__file__).with_name("data")
DEMO_PREFIX = "demo-"
DEMO_VERIFIED_BY = "It is a made up demo fundraiser, not a real appeal."
RESERVED_DOMAINS = ("example.org", "example.net", "example.com")


class RegistryError(ValueError):
    pass


class Registry:
    """The verified fundraisers, held in memory for the checks (D5)."""

    def __init__(self, entries: Iterable[RegistryEntry]) -> None:
        self._by_id = {entry.id: entry for entry in entries}

    def __iter__(self) -> Iterator[RegistryEntry]:
        return iter(self._by_id.values())

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, entry_id: str) -> RegistryEntry | None:
        return self._by_id.get(entry_id)


def load_registry(data_dir: Path = DATA_DIR) -> Registry:
    return Registry(_load_file(path) for path in sorted(data_dir.glob("*.json")))


def _load_file(path: Path) -> RegistryEntry:
    try:
        entry = RegistryEntry.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise RegistryError(f"{path.name} is not a valid registry entry: {error}") from error
    if path.stem != entry.id:
        raise RegistryError(f"{path.name} must be named {entry.id}.json")
    check_entry(entry)
    return entry


def check_entry(entry: RegistryEntry) -> None:
    """The rules every entry meets, from a file or from the vetter console (T5.1)."""
    if str(entry.official_url).rstrip("/") not in {p.rstrip("/") for p in entry.payees}:
        raise RegistryError(f"{entry.id}: official_url must also be listed in payees")
    if not entry.verified_by.endswith("."):
        raise RegistryError(f"{entry.id}: verified_by must be one sentence ending in a full stop")
    if entry.id.startswith(DEMO_PREFIX):
        _check_demo(entry)


def _check_demo(entry: RegistryEntry) -> None:
    """Demo money must never reach a real account (E28)."""
    if not entry.sample or entry.verified_by != DEMO_VERIFIED_BY:
        raise RegistryError(f"{entry.id}: a demo entry needs sample true and the demo verified_by")
    urls = [str(entry.official_url), str(entry.verified_source_url), *entry.payees]
    if not all(_on_reserved_domain(url) for url in urls):
        raise RegistryError(f"{entry.id}: demo payees and links must use reserved example domains")


def _on_reserved_domain(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    on_reserved = any(host == d or host.endswith(f".{d}") for d in RESERVED_DOMAINS)
    return parts.scheme in ("http", "https") and on_reserved
