import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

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
EMAIL_DOMAIN = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
BARE_HOST = re.compile(
    r"(?<![\w@./-])((?:[a-z0-9-]+\.)+"
    r"(?:com|org|net|io|co|me|app|xyz|info|biz|dev|ai|uk|us|ly|gg|link|site|online|shop|store"
    r"|help|care|charity|foundation|fund|ngo|page|be|ca|au|pk|ps|sd|tr|my|sa|ae|ng|bd|eg|jo|lb"
    r"|example|test|invalid|localhost))(?![\w.-])",
    re.IGNORECASE,
)
STRING_ESCAPE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|[ntr])")
IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".localhost")
RESERVED_DOMAINS = ("example.org", "example.net", "example.com")
REAL_DOMAINS_NAMED_ON_PURPOSE = (
    "gofundme.com",
    "gofundme.org",
    "gofund.me",
    "launchgood.com",
    "justgiving.com",
    "chuffed.org",
    "donorbox.org",
    "paypal.me",
    "paypal.com",
    "cash.app",
    "venmo.com",
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "buff.ly",
    "rebrand.ly",
    "youtu.be",
    "instagram.com",
    "islamic-relief.org",
    "muslimaid.org",
    "humanappeal.org.uk",
    "pennyappeal.org",
    "redcross.org.uk",
    "redcross.ca",
    "unicefusa.org",
    "gofundraise.com.au",
    "gofundme.co.uk",
    "charitycommission.gov.uk",
    "muslimhands.org.uk",
)
REAL_HOST_PATH = re.compile(
    r"(?<![\w.-])((?:[\w-]+\.)*(?:"
    + "|".join(re.escape(domain) for domain in REAL_DOMAINS_NAMED_ON_PURPOSE)
    + r"))(/[^\s\"'<>)\]]*)",
    re.IGNORECASE,
)
PATH_STRUCTURE = {
    "f",
    "u",
    "c",
    "campaign",
    "crowdfunding",
    "fundraising",
    "page",
    "project",
    "v4",
    "paypalme",
    "pools",
    "current-funds",
}
LOCALE = re.compile(r"[a-z]{2}(?:-[a-z]{2})?", re.IGNORECASE)
PLATFORM_OWN_PAGES = (
    ("help.gofundme.com", "/hc"),
    ("gofundme.com", "/c/"),
    ("launchgood.com", "/discover"),
    ("paypal.com", "/donate"),
    ("paypal.com", "/us/"),
    ("register-of-charities.charitycommission.gov.uk", "/en/charity-search/"),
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


def is_reserved_host(host: str) -> bool:
    host = host.lower()
    return host.endswith(RESERVED_SUFFIXES) or any(
        host == domain or host.endswith("." + domain) for domain in RESERVED_DOMAINS
    )


def is_allowed_host(host: str) -> bool:
    return is_reserved_host(host) or any(
        host.lower() == domain or host.lower().endswith("." + domain)
        for domain in REAL_DOMAINS_NAMED_ON_PURPOSE
    )


def hosts_in(text: str) -> Iterator[str]:
    """Hosts after http(s):// and bare ones, minus ports, IP literals and f-string placeholders."""
    text = STRING_ESCAPE.sub(" ", text)
    for match in URL_HOST.finditer(text):
        host = match.group(1)
        if host.startswith("[") or "{" in host or "}" in host:
            continue
        host = host.split(":")[0]
        if not IPV4.fullmatch(host):
            yield host
    for match in BARE_HOST.finditer(text):
        host = match.group(1)
        constant_attribute = host.rsplit(".", 1)[1].isupper() and not host.isupper()
        module = ROOT.joinpath(*host.split("."))
        repo_import_path = module.with_suffix(".py").is_file() or module.is_dir()
        if not constant_attribute and not repo_import_path:
            yield host


def unclaimed_real_paths(text: str) -> Iterator[str]:
    """Links on a real platform whose fundraiser, handle or short code is not example or demo."""
    text = STRING_ESCAPE.sub(" ", text)
    for match in REAL_HOST_PATH.finditer(text):
        host, path = match.group(1).lower(), match.group(2)
        own_page = any(
            (host == domain or host.endswith("." + domain)) and path.lower().startswith(prefix)
            for domain, prefix in PLATFORM_OWN_PAGES
        )
        segments = [s for s in re.split(r"[/?#]", path.split("?")[0]) if s]
        leading_locale = len(segments) > 1 and bool(LOCALE.fullmatch(segments[0]))
        names = [
            s
            for i, s in enumerate(segments)
            if s.lower() not in PATH_STRUCTURE and not (i == 0 and leading_locale)
        ]
        placeholder = bool(names) and names[0].startswith("{")
        safe = not names or names[0].lstrip("$").lower().startswith(SAFE_PREFIXES)
        if not own_page and not placeholder and not safe:
            yield host + path


def test_email_addresses_in_tests_and_eval_use_reserved_domains() -> None:
    """A made up mail domain can be registered by anyone, and mail sent to it reaches them."""
    unsafe = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in scanned_files()
        for match in EMAIL_DOMAIN.finditer(path.read_text(encoding="utf-8"))
        if not is_reserved_host(match.group(1))
    ]

    assert unsafe == []


def test_made_up_domains_in_tests_and_eval_are_reserved() -> None:
    """A made up domain can be registered by anyone; the repo must not call a real one a copy."""
    unsafe = [
        f"{path.relative_to(ROOT)}: {host}"
        for path in scanned_files()
        for host in hosts_in(path.read_text(encoding="utf-8"))
        if not is_allowed_host(host)
    ]

    assert unsafe == []


def joined(*parts: str) -> str:
    """Build a bad example at run time, so this file holds no bad literal for the scans."""
    return "".join(parts)


LOOKALIKE = joined("gofundme-help", ".xyz")
APP_SUBDOMAIN = joined("app.gofundme-help", ".xyz")
TESTS_SUBDOMAIN = joined("tests.donate-help", ".org")


def test_domain_guard_refuses_a_registrable_lookalike() -> None:
    assert not is_allowed_host(LOOKALIKE)
    assert is_allowed_host("gofundme-help.example")
    assert is_allowed_host("www.gofundme.com")
    assert not is_reserved_host("www.gofundme.com")


def test_domain_guard_reads_bare_hosts_and_skips_ports_ips_and_placeholders() -> None:
    capitals = joined("GOFUNDME-HELP", ".COM")
    country = joined("donate-help", ".my")
    link_tld = joined("appeal-help", ".link")
    eval_prefix = joined("evaluate-donate", ".my")
    text = (
        '"https://site.example:8443/x" http://[::1]:80 https://{PUBLIC_IP}/ '
        f'http://127.0.0.1:9 one.example:{{port}} "\\n{LOOKALIKE}/f/x" logging.INFO'
        f" {capitals}/f/x {country} CheckName.LINK"
        f" {link_tld} {eval_prefix} {APP_SUBDOMAIN} {TESTS_SUBDOMAIN}"
    )

    assert list(hosts_in(text)) == [
        "site.example",
        "one.example",
        LOOKALIKE,
        capitals,
        country,
        link_tld,
        eval_prefix,
        APP_SUBDOMAIN,
        TESTS_SUBDOMAIN,
    ]


def test_paths_on_real_platforms_start_with_example_or_demo() -> None:
    """A real platform's unclaimed fundraiser, handle or short code can be claimed by anyone."""
    unsafe = [
        f"{path.relative_to(ROOT)}: {link}"
        for path in scanned_files()
        for link in unclaimed_real_paths(path.read_text(encoding="utf-8"))
    ]

    assert unsafe == []


def test_platform_path_guard_reads_names_after_structure_and_skips_own_pages() -> None:
    fundraiser = joined("gofundme.com/f/", "help-amina")
    pool = joined("paypal.com/pools/c/", "8xPool")
    short_code = joined("bit.ly/", "3xYz")
    two_letter_handle = joined("paypal.me/", "jo")
    two_letter_slug = joined("gofundme.com/f/", "ab-cd")
    text = (
        f"{fundraiser} www.gofundme.com/en-gb/f/example-appeal "
        f"{pool} cash.app/$ExampleHelp {short_code} venmo.com/u/demo-zakat "
        "help.gofundme.com/hc/en-us www.gofundme.com/c/safety/giving-guarantee "
        "launchgood.com/discover paypal.com/donate/?hosted_button_id=AB12 humanappeal.org.uk/"
        f" www.launchgood.com/campaign/{{slug}} {two_letter_handle} {two_letter_slug}"
    )

    assert list(unclaimed_real_paths(text)) == [
        fundraiser,
        pool,
        short_code,
        two_letter_handle,
        two_letter_slug,
    ]


def test_domain_guard_skips_only_real_repo_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app" / "checks").mkdir(parents=True)
    (tmp_path / "app" / "checks" / "link.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    text = joined("import app.checks", ".link ", APP_SUBDOMAIN, " ", TESTS_SUBDOMAIN)

    assert list(hosts_in(text)) == [APP_SUBDOMAIN, TESTS_SUBDOMAIN]
