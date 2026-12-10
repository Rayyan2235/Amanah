import json
from pathlib import Path
from typing import Any

import pytest

from app.registry.loader import DEMO_VERIFIED_BY, RegistryError, load_registry


def entry(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "demo-test-fund",
        "name": "Test fund",
        "cause": "medical",
        "story_text": "A made up story.",
        "official_url": "https://example.org/demo/test-fund",
        "payees": ["https://example.org/demo/test-fund", "https://example.net/pay/demo-test"],
        "verified_by": DEMO_VERIFIED_BY,
        "verified_source_url": "https://example.org/demo/test-fund",
        "sample": True,
    }
    return base | overrides


def write(folder: Path, *entries: dict[str, Any]) -> Path:
    for item in entries:
        (folder / f"{item['id']}.json").write_text(json.dumps(item), encoding="utf-8")
    return folder


def test_loads_every_file_and_finds_entries_by_id(tmp_path: Path) -> None:
    registry = load_registry(write(tmp_path, entry(), entry(id="demo-other-fund")))

    assert len(registry) == 2
    assert {e.id for e in registry} == {"demo-test-fund", "demo-other-fund"}
    found = registry.get("demo-other-fund")
    assert found is not None and found.name == "Test fund"
    assert registry.get("missing") is None


def test_file_name_must_match_the_entry_id(tmp_path: Path) -> None:
    (tmp_path / "wrong-name.json").write_text(json.dumps(entry()), encoding="utf-8")

    with pytest.raises(RegistryError, match="wrong-name.json"):
        load_registry(tmp_path)


def test_verified_by_must_be_a_full_sentence(tmp_path: Path) -> None:
    write(tmp_path, entry(id="lg-medical-x", sample=False, verified_by="Listed on a hub"))

    with pytest.raises(RegistryError, match="full stop"):
        load_registry(tmp_path)


def test_official_url_must_be_one_of_the_payees(tmp_path: Path) -> None:
    """Otherwise an appeal linking the real page reads as a different payee (E39)."""
    write(tmp_path, entry(payees=["https://example.net/pay/demo-test"]))

    with pytest.raises(RegistryError, match="official_url"):
        load_registry(tmp_path)


def test_official_url_in_payees_ignores_a_trailing_slash(tmp_path: Path) -> None:
    payees = ["https://example.org/demo/test-fund/"]
    registry = load_registry(write(tmp_path, entry(payees=payees)))

    assert len(registry) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"payees": ["https://example.org/demo/test-fund", "https://paypal.me/demo-amanah"]},
        {"payees": ["https://example.org/demo/test-fund", "$DemoAmanah"]},
        {
            "official_url": "https://www.gofundme.com/f/demo",
            "payees": ["https://www.gofundme.com/f/demo"],
        },
        {"verified_source_url": "https://www.launchgood.com/demo"},
        {"payees": ["https://example.org/demo/test-fund", "https://example.org.evil.test/pay"]},
    ],
)
def test_demo_entries_use_only_reserved_example_domains(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    write(tmp_path, entry(**overrides))

    with pytest.raises(RegistryError, match="reserved example domains"):
        load_registry(tmp_path)


@pytest.mark.parametrize(
    "overrides", [{"sample": False}, {"verified_by": "It is verified by our team."}]
)
def test_demo_entries_are_labelled_as_demos(tmp_path: Path, overrides: dict[str, Any]) -> None:
    write(tmp_path, entry(**overrides))

    with pytest.raises(RegistryError, match="demo"):
        load_registry(tmp_path)


def test_the_shipped_registry_holds_the_approved_rows_and_the_demos() -> None:
    entries = list(load_registry())
    demos = [e for e in entries if e.id.startswith("demo-")]

    assert len(demos) >= 2
    assert len(entries) - len(demos) >= 30


def test_real_photos_are_stored_as_hashes_with_their_source_only() -> None:
    """Campaign photos never enter the public repo (E20)."""
    real_images = [i for e in load_registry() if not e.sample for i in e.images]

    assert real_images
    assert all(i.path is None and i.source_url and i.phashes for i in real_images)


def test_shipped_entries_are_samples_exactly_when_they_are_demos() -> None:
    assert all(e.sample == e.id.startswith("demo-") for e in load_registry())
