import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCANNED = [ROOT / "tests", ROOT / "eval"]
HANDLE_PATTERNS = [
    re.compile(r"paypal\.me/([\w.-]+)", re.IGNORECASE),
    re.compile(r"\$([A-Za-z][\w]*)"),
    re.compile(r"venmo\.com/(?:u/)?([\w-]+)", re.IGNORECASE),
    re.compile(r"venmo\b[^\w@\n]*@([\w-]+)", re.IGNORECASE),
]
SAFE_PREFIXES = ("example", "demo")

URL_HOST = re.compile(r"https?://([^/\s\"'?#)]+)", re.IGNORECASE)
RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".localhost")
RESERVED_DOMAINS = ("example.org", "example.net", "example.com")
REAL_DOMAINS_NAMED_ON_PURPOSE = (
    "gofundme.com",
    "launchgood.com",
    "paypal.me",
    "paypal.com",
    "cash.app",
    "venmo.com",
    "islamic-relief.org",
    "muslimaid.org",
    "humanappeal.org.uk",
    "pennyappeal.org",
)


def scanned_files() -> list[Path]:
    return [
        path
        for folder in SCANNED
        for path in folder.rglob("*")
        if path.suffix in {".py", ".json"} and "__pycache__" not in path.parts
    ]


def test_payment_handles_in_tests_and_eval_start_with_example_or_demo() -> None:
    """An unclaimed handle can be registered later by anyone, and money sent to it reaches them."""
    unsafe = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in scanned_files()
        for pattern in HANDLE_PATTERNS
        for match in pattern.finditer(path.read_text(encoding="utf-8"))
        if not match.group(1).lower().startswith(SAFE_PREFIXES)
    ]

    assert unsafe == []


def is_allowed_host(host: str) -> bool:
    host = host.lower()
    return host.endswith(RESERVED_SUFFIXES) or any(
        host == domain or host.endswith("." + domain)
        for domain in RESERVED_DOMAINS + REAL_DOMAINS_NAMED_ON_PURPOSE
    )


def test_made_up_domains_in_the_eval_are_reserved() -> None:
    """A made up domain can be registered by anyone; the repo must not call a real one a copy."""
    eval_files = [path for path in scanned_files() if ROOT / "eval" in path.parents]
    unsafe = [
        f"{path.relative_to(ROOT)}: {match.group(1)}"
        for path in eval_files
        for match in URL_HOST.finditer(path.read_text(encoding="utf-8"))
        if not is_allowed_host(match.group(1))
    ]

    assert unsafe == []


def test_domain_guard_refuses_a_registrable_lookalike() -> None:
    assert not is_allowed_host("gofundme-help.xyz")
    assert is_allowed_host("gofundme-help.example")
    assert is_allowed_host("www.gofundme.com")
