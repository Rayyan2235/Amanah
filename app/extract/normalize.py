"""The one payee and link normaliser (E31). Spec: planner A's table, plan section 3.

Normalising may only remove differences that cannot change where the money goes.
"""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import BaseModel, ConfigDict

from app.extract.schema import PayeeKind

CAMPAIGN_HOSTS = (
    "gofundme.com",
    "gofundme.org",
    "launchgood.com",
    "justgiving.com",
    "chuffed.org",
    "givebutter.com",
    "donorbox.org",
    "globalgiving.org",
    "ketto.org",
    "milaap.org",
    "crowdfunder.co.uk",
    "gogetfunding.com",
)
SHORTENER_HOSTS = (
    "gofund.me",
    "bit.ly",
    "tinyurl.com",
    "t.ly",
    "cutt.ly",
    "rb.gy",
    "is.gd",
    "ow.ly",
    "shorturl.at",
    "goo.gl",
    "t.co",
    "buff.ly",
    "rebrand.ly",
    "tiny.cc",
    "lnkd.in",
)
PAYMENT_HOSTS = {
    "paypal.me": PayeeKind.PAYPAL,
    "paypal.com": PayeeKind.PAYPAL,
    "cash.app": PayeeKind.CASHAPP,
    "cash.me": PayeeKind.CASHAPP,
    "venmo.com": PayeeKind.VENMO,
}
# "cash" alone is an ordinary word, so Cash App goes by its full name.
PLATFORM_NAMES = tuple(
    dict.fromkeys(
        [host.split(".")[0] for host in (*CAMPAIGN_HOSTS, *PAYMENT_HOSTS) if host[:5] != "cash."]
        + ["cashapp"]
    )
)
_HOST_KINDS: dict[str, PayeeKind] = PAYMENT_HOSTS | {
    host: PayeeKind.CAMPAIGN_URL for host in CAMPAIGN_HOSTS + SHORTENER_HOSTS
}

_PLATFORM_SLUGS = (
    (
        "gofundme",
        "gofundme.com",
        re.compile(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?f/([^/]+)", re.IGNORECASE),
    ),
    ("launchgood", "launchgood.com", re.compile(r"/(?:v4/)?campaign/([^/]+)")),
    ("chuffed", "chuffed.org", re.compile(r"/project/([^/]+)")),
    ("justgiving", "justgiving.com", re.compile(r"/(?:crowdfunding|page|fundraising)/([^/]+)")),
)
_TRACKING_PARAMS = {"fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "ref", "s"}

_LABEL = re.compile(
    r"(paypal(?:\s+email)?|cash\s?app|venmo|zelle|bank|other)(?:\s*:\s*|\s+)(?!//)(\S.*)",
    re.IGNORECASE,
)
_LABEL_KINDS = {
    "paypal": PayeeKind.PAYPAL,
    "paypalemail": PayeeKind.PAYPAL,
    "zelle": PayeeKind.OTHER,
    "cashapp": PayeeKind.CASHAPP,
    "venmo": PayeeKind.VENMO,
    "bank": PayeeKind.BANK_ACCOUNT,
    "other": PayeeKind.OTHER,
}
_BASE58 = "[a-km-zA-HJ-NP-Z1-9]"
_IBAN = re.compile(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}")
_TRUNCATED = re.compile(
    rf"(?:0x[0-9a-f]{{2,}}|bc1[0-9a-z]+|[13T]{_BASE58}{{2,}})(?:\.{{2,}}|…)[0-9a-z]{{2,}}",
    re.IGNORECASE,
)
_ETH = re.compile(r"0x[0-9a-fA-F]{40}")
_BECH32 = re.compile(r"bc1[ac-hj-np-z02-9]{11,71}", re.IGNORECASE)
_BASE58_WALLET = re.compile(rf"(?=.*[A-Za-z])(?:[13]{_BASE58}{{25,34}}|T{_BASE58}{{33}})")
_URL = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:[:/?#].*)?", re.IGNORECASE)
_UK_ACCOUNT = re.compile(
    r"(?:sort(?:\s*code)?\W*)?(\d{2})[- ]?(\d{2})[- ]?(\d{2})\W+"
    r"(?:(?:a/c|acc(?:ount)?)(?:\s*(?:no|number))?\W*)?(\d{8})",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DIGITS = re.compile(r"\+?[\d\s\-().]{6,}")


class NormalizedPayee(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: PayeeKind
    key: str
    comparable: bool = True
    note: str | None = None


def host_kind(host: str) -> PayeeKind | None:
    labels = host.lower().split(".")
    for i in range(len(labels) - 1):
        kind = _HOST_KINDS.get(".".join(labels[i:]))
        if kind is not None:
            return kind
    return None


def names_platform(host: str) -> bool:
    """A host dressed up as a payment or campaign platform it does not belong to."""
    host = host.lower()
    if host_kind(host) is not None:
        return False
    labels = host.split(".")
    joined = [label.replace("-", "") for label in labels]
    tokens = {token for label in labels for token in label.split("-")} | set(joined)
    return any(
        name in tokens or (len(name) >= 6 and any(name in label for label in joined))
        for name in PLATFORM_NAMES
    )


def normalize_payee(raw: str, kind_hint: PayeeKind | None = None) -> NormalizedPayee:
    """The string's shape decides the kind; the hint only settles shapes that fit many kinds."""
    value = " ".join(raw.split())
    label = _LABEL.fullmatch(value)
    if label:
        kind_hint = _LABEL_KINDS[re.sub(r"\s", "", label.group(1).lower())]
        value = label.group(2)
    return (
        _iban(value)
        or _crypto(value)
        or _url(value)
        or _uk_account(value)
        or _by_hint(value, kind_hint)
    )


def _iban(value: str) -> NormalizedPayee | None:
    compact = re.sub(r"[\s.\-]", "", value).upper()
    if not _IBAN.fullmatch(compact) or sum(c.isdigit() for c in compact[4:]) < 8:
        return None
    rearranged = compact[4:] + compact[:4]
    valid = int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1
    return NormalizedPayee(
        kind=PayeeKind.BANK_ACCOUNT,
        key=f"iban:{compact}",
        note=None if valid else "iban_invalid",
    )


def _crypto(value: str) -> NormalizedPayee | None:
    address = re.sub(r"^(?:bitcoin|ethereum|tron):", "", value, flags=re.IGNORECASE)
    address = address.split("?", 1)[0]
    if _TRUNCATED.fullmatch(address):
        return NormalizedPayee(
            kind=PayeeKind.CRYPTO_WALLET,
            key=f"crypto:{address.lower()}",
            comparable=False,
            note="truncated",
        )
    if _ETH.fullmatch(address) or _BECH32.fullmatch(address):
        return NormalizedPayee(kind=PayeeKind.CRYPTO_WALLET, key=f"crypto:{address.lower()}")
    if _BASE58_WALLET.fullmatch(address):
        return NormalizedPayee(kind=PayeeKind.CRYPTO_WALLET, key=f"crypto:{address}")
    return None


def _url(value: str) -> NormalizedPayee | None:
    if not _URL.fullmatch(value):
        return None
    parts = urlsplit(value if "://" in value else f"https://{value}")
    host = (parts.hostname or "").removeprefix("www.")
    segments = [s for s in parts.path.split("/") if s]
    platform = host_kind(host)
    kind = platform or PayeeKind.CAMPAIGN_URL
    handle = _service_handle(kind, host, segments, parts.query)
    if handle is not None:
        return NormalizedPayee(kind=kind, key=handle)
    if platform is PayeeKind.CAMPAIGN_URL:
        platform_key = _platform_key(host, parts.path)
        if platform_key is not None:
            return NormalizedPayee(kind=kind, key=platform_key)
        if host in SHORTENER_HOSTS:
            return NormalizedPayee(
                kind=kind, key=f"url:{host}{parts.path}", comparable=False, note="shortener"
            )
    if platform is not None and (
        platform is not PayeeKind.CAMPAIGN_URL or _slug_host(host) is not None or not segments
    ):
        return NormalizedPayee(
            kind=kind,
            key=f"url:{host}{parts.path.rstrip('/')}",
            comparable=False,
            note="not_a_payee",
        )
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _tracking(k)]
    query = f"?{urlencode(kept)}" if kept else ""
    return NormalizedPayee(kind=kind, key=f"url:{host}{parts.path.rstrip('/')}{query}")


def _service_handle(kind: PayeeKind, host: str, segments: list[str], query: str) -> str | None:
    if kind is PayeeKind.PAYPAL:
        if host == "paypal.me" and segments:
            return f"paypal:{segments[0].lower()}"
        if segments[:1] == ["paypalme"] and len(segments) > 1:
            return f"paypal:{segments[1].lower()}"
        if segments[:1] == ["donate"]:
            button = dict(parse_qsl(query)).get("hosted_button_id")
            return f"paypal-button:{button}" if button else None
        if segments[:1] == ["pools"] and len(segments) > 1:
            return f"paypal-pool:{segments[-1]}"
    if kind is PayeeKind.CASHAPP and segments and segments[0].startswith("$"):
        return f"cashapp:{segments[0][1:].lower()}"
    if kind is PayeeKind.VENMO:
        names = [s for s in segments if s != "u"]
        if names:
            return f"venmo:{names[0].lower()}"
    return None


def _slug_host(host: str) -> tuple[str, re.Pattern[str]] | None:
    """A platform whose campaign links we can recognise, so its other pages are not payees."""
    for platform, platform_host, pattern in _PLATFORM_SLUGS:
        if host == platform_host or host.endswith(f".{platform_host}"):
            return platform, pattern
    return None


def _platform_key(host: str, path: str) -> str | None:
    slug = _slug_host(host)
    match = slug[1].match(path) if slug else None
    return f"{slug[0]}:{match.group(1).lower()}" if slug and match else None


def _tracking(param: str) -> bool:
    return param.lower().startswith("utm_") or param.lower() in _TRACKING_PARAMS


def _uk_account(value: str) -> NormalizedPayee | None:
    match = _UK_ACCOUNT.fullmatch(value)
    if not match:
        return None
    sort_code = "".join(match.group(1, 2, 3))
    return NormalizedPayee(kind=PayeeKind.BANK_ACCOUNT, key=f"ukacct:{sort_code}-{match.group(4)}")


def _by_hint(value: str, hint: PayeeKind | None) -> NormalizedPayee:
    if _EMAIL.fullmatch(value):
        if hint is PayeeKind.PAYPAL:
            return NormalizedPayee(kind=hint, key=f"paypal-email:{value.lower()}")
        return NormalizedPayee(kind=PayeeKind.OTHER, key=f"other:{value.lower()}")
    if re.fullmatch(r"\$[A-Za-z][A-Za-z0-9_]{0,19}", value) or (
        hint is PayeeKind.CASHAPP and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,19}", value)
    ):
        return NormalizedPayee(kind=PayeeKind.CASHAPP, key=f"cashapp:{value.lstrip('$').lower()}")
    if hint is PayeeKind.VENMO and re.fullmatch(r"@?[\w\-]{4,30}", value):
        return NormalizedPayee(kind=hint, key=f"venmo:{value.lstrip('@').lower()}")
    if hint is PayeeKind.PAYPAL and re.fullmatch(r"[\w\-]+", value):
        return NormalizedPayee(kind=hint, key=f"paypal:{value.lower()}")
    digits = re.sub(r"\D", "", value)
    if _DIGITS.fullmatch(value) and len(digits) >= 6:
        if hint is PayeeKind.BANK_ACCOUNT and len(digits) == 8:
            # A UK account without its sort code: half of the details, so it cannot be compared.
            return NormalizedPayee(
                kind=hint, key=f"bank:{digits}", comparable=False, note="partial_bank"
            )
        if hint is PayeeKind.BANK_ACCOUNT:
            return NormalizedPayee(kind=hint, key=f"bank:{digits}", note="no_bank_code")
        plus = "+" if value.startswith("+") else ""
        return NormalizedPayee(kind=PayeeKind.OTHER, key=f"other:{plus}{digits}")
    if not value:
        return NormalizedPayee(kind=PayeeKind.OTHER, key="other:", comparable=False, note="empty")
    return NormalizedPayee(kind=PayeeKind.OTHER, key=f"other:{value}")
