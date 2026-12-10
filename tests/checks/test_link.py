import pytest

from app.checks import link
from app.checks.known_domains import known_domains
from app.checks.signals import CheckName, LinkFinding, Outcome, Signal
from app.extract.regex import extract_regex
from app.extract.schema import Extracted, Payee, PayeeKind
from app.registry.loader import load_registry
from app.registry.models import RegistryEntry
from app.shared.http import BlockedAddress, FetchError, FetchResult
from eval.cases import Bucket, EvalCase, load_cases, load_sample_registry
from eval.run_eval import recorded_http_answer

GOFUNDME_ENTRY = "https://www.gofundme.com/f/example-appeal"
LAUNCHGOOD_ENTRY = "https://www.launchgood.com/campaign/example_wells"
CYRILLIC_DEMO = "d\u0435mo.test"
PUNYCODE_DEMO = CYRILLIC_DEMO.encode("idna").decode("ascii")


def entry(entry_id: str, url: str) -> RegistryEntry:
    return RegistryEntry.model_validate(
        {
            "id": entry_id,
            "name": "Example appeal",
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": url,
            "payees": [url],
            "verified_by": "It is a made up entry for tests.",
            "verified_source_url": url,
        }
    )


ENTRIES = [
    entry("e1", GOFUNDME_ENTRY),
    entry("e2", LAUNCHGOOD_ENTRY),
    entry("e3", "https://example.org/fundraisers/example-appeal"),
    entry("e4", "https://www.demo.test/fundraisers/example-appeal"),
]
KNOWN = known_domains(ENTRIES)


class StubHttp:
    """Answers 200 at the asked address unless told otherwise, and records every fetch."""

    def __init__(self, answers: dict[str, FetchResult | Exception] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[str] = []

    async def fetch_public(self, url: str) -> FetchResult:
        self.calls.append(url)
        answer = self.answers.get(url, FetchResult(status=200, url=url, hops=(url,), body=b""))
        if isinstance(answer, Exception):
            raise answer
        return answer


def redirect(url: str, final: str, status: int = 200) -> FetchResult:
    return FetchResult(status=status, url=final, hops=(url, final), body=b"")


async def run(*links: str, http: StubHttp | None = None) -> Signal:
    return await link.check_link(Extracted(text="", links=links), ENTRIES, http or StubHttp())


@pytest.mark.parametrize(
    ("url", "finding", "rule", "lookalike_of"),
    [
        ("https://www.gofundme.com/f/x", LinkFinding.KNOWN, None, None),
        ("https://donate.example.org/", LinkFinding.KNOWN, None, None),
        ("https://islamic-relief.org/appeal", LinkFinding.KNOWN, None, None),
        ("example.org/fundraisers/anything", LinkFinding.KNOWN, None, None),
        ("javascript:alert(1)", LinkFinding.BAD_SCHEME, None, None),
        ("ftp://gofundme.com/f/x", LinkFinding.BAD_SCHEME, None, None),
        (f"https://{PUNYCODE_DEMO}/x", LinkFinding.LOOKALIKE_DOMAIN, "punycode", "demo.test"),
        (f"https://{CYRILLIC_DEMO}/x", LinkFinding.LOOKALIKE_DOMAIN, "punycode", "demo.test"),
        (
            "https://gofundrne.example/f/x",
            LinkFinding.LOOKALIKE_DOMAIN,
            "confusable",
            "gofundme.com",
        ),
        ("launchg00d.example/x", LinkFinding.LOOKALIKE_DOMAIN, "confusable", "launchgood.com"),
        (
            "https://gofundme.test/f/x",
            LinkFinding.LOOKALIKE_DOMAIN,
            "same_label_other_suffix",
            None,
        ),
        (
            "https://example.net/pay/copy-seven",
            LinkFinding.LOOKALIKE_DOMAIN,
            "same_label_other_suffix",
            "example.org",
        ),
        ("https://gofunme.example/f/x", LinkFinding.LOOKALIKE_DOMAIN, "edit_distance", None),
        ("lauchgood.example", LinkFinding.LOOKALIKE_DOMAIN, "edit_distance", "launchgood.com"),
        ("isalmic-relief.example", LinkFinding.LOOKALIKE_DOMAIN, "edit_distance", None),
        ("https://gofundme-help.test/f/x", LinkFinding.LOOKALIKE_DOMAIN, "extra_words", None),
        (
            "https://gofundme-help.example/f/example-eye-surgery",
            LinkFinding.LOOKALIKE_DOMAIN,
            "extra_words",
            "gofundme.com",
        ),
        ("gofundmesupport.example", LinkFinding.LOOKALIKE_DOMAIN, "extra_words", "gofundme.com"),
        (
            "https://gofundme.secure-donate.example/",
            LinkFinding.LOOKALIKE_DOMAIN,
            "subdomain",
            None,
        ),
        ("paypal.com.verify-pay.example", LinkFinding.LOOKALIKE_DOMAIN, "subdomain", None),
        ("https://bit.ly/3abc", LinkFinding.SHORTENER, None, None),
        ("https://msn.example", LinkFinding.UNKNOWN_DOMAIN, None, None),
        ("https://my-family-relief.example/", LinkFinding.UNKNOWN_DOMAIN, None, None),
        ("cash-for-books.example", LinkFinding.UNKNOWN_DOMAIN, None, None),
        ("zakat-foundation.example", LinkFinding.UNKNOWN_DOMAIN, None, None),
        ("http://169.254.169.254/latest/meta-data", LinkFinding.UNKNOWN_DOMAIN, None, None),
    ],
)
def test_classify_domain(
    url: str, finding: LinkFinding, rule: str | None, lookalike_of: str | None
) -> None:
    result = link.classify_domain(url, KNOWN)
    assert (result.finding, result.rule) == (finding, rule)
    if lookalike_of is not None:
        assert result.lookalike_of == lookalike_of


@pytest.mark.anyio
async def test_1_entry_page_matches() -> None:
    signal = await run(f"{GOFUNDME_ENTRY}?utm_source=wa")
    assert (signal.check, signal.outcome, signal.entry_id) == (
        CheckName.LINK,
        Outcome.MATCHED,
        "e1",
    )
    assert signal.evidence["finding"] == LinkFinding.ENTRY_PAGE
    assert signal.evidence["worst_domain"] == "gofundme.com"


@pytest.mark.anyio
async def test_2_lookalike_is_not_fetched() -> None:
    http = StubHttp()
    signal = await run("https://gofundme-help.test/f/example-appeal", http=http)
    assert (signal.outcome, signal.entry_id) == (Outcome.NOT_MATCHED, None)
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN
    assert signal.evidence["worst_domain"] == "gofundme-help.test"
    assert signal.evidence["lookalike_of"] == "gofundme.com"
    assert signal.evidence["lookalike_rule"] == "extra_words"
    assert http.calls == []


@pytest.mark.anyio
async def test_6_shortener_to_an_entry_page_matches() -> None:
    http = StubHttp({"https://bit.ly/3abc": redirect("https://bit.ly/3abc", LAUNCHGOOD_ENTRY)})
    signal = await run("https://bit.ly/3abc", http=http)
    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, "e2")
    assert signal.evidence["shortener_resolved"] is True


@pytest.mark.anyio
async def test_7_shortener_to_a_lookalike() -> None:
    url = "https://bit.ly/3abc"
    signal = await run(url, http=StubHttp({url: redirect(url, "https://launchg00d.example/x")}))
    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN
    assert signal.evidence["worst_domain"] == "launchg00d.example"


@pytest.mark.anyio
async def test_a_shortener_that_cannot_be_resolved_stays_a_shortener() -> None:
    url = "https://bit.ly/3abc"
    signal = await run(url, http=StubHttp({url: FetchError("timeout")}))
    assert signal.evidence["finding"] == LinkFinding.SHORTENER
    assert signal.evidence["shortener_resolved"] is False


@pytest.mark.anyio
async def test_8_removed_campaign_redirected_home_is_missing() -> None:
    url = "https://www.gofundme.com/f/removed-campaign"
    signal = await run(url, http=StubHttp({url: redirect(url, "https://www.gofundme.com/")}))
    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["finding"] == LinkFinding.PAGE_MISSING


@pytest.mark.anyio
@pytest.mark.parametrize("status", [404, 410])
async def test_gone_status_is_missing(status: int) -> None:
    url = "https://www.gofundme.com/f/removed-campaign"
    signal = await run(url, http=StubHttp({url: redirect(url, url, status)}))
    assert signal.evidence["finding"] == LinkFinding.PAGE_MISSING


@pytest.mark.anyio
@pytest.mark.parametrize("answer", [403, 429, 503, 500, FetchError("timeout")])
async def test_9_blocked_or_failed_fetch_is_never_missing(answer: int | Exception) -> None:
    url = "https://www.gofundme.com/f/x"
    result = answer if isinstance(answer, Exception) else redirect(url, url, answer)
    signal = await run(url, http=StubHttp({url: result}))
    assert signal.evidence["finding"] == LinkFinding.FETCH_FAILED


@pytest.mark.anyio
async def test_10_blocked_address() -> None:
    url = "http://169.254.169.254/latest/meta-data"
    signal = await run(url, http=StubHttp({url: BlockedAddress("metadata address")}))
    assert (signal.outcome, signal.evidence["finding"]) == (
        Outcome.NOT_MATCHED,
        LinkFinding.BLOCKED_ADDRESS,
    )


@pytest.mark.anyio
async def test_known_platform_page_that_is_not_an_entry() -> None:
    signal = await run("https://www.gofundme.com/f/someone-else")
    assert (signal.outcome, signal.evidence["finding"]) == (Outcome.NOT_MATCHED, LinkFinding.KNOWN)


@pytest.mark.anyio
async def test_unknown_domain_that_answers() -> None:
    signal = await run("https://my-family-relief.example/")
    assert signal.evidence["finding"] == LinkFinding.UNKNOWN_DOMAIN


@pytest.mark.anyio
async def test_12_no_links() -> None:
    signal = await run()
    assert (signal.outcome, signal.entry_id) == (Outcome.NO_INPUT, None)


@pytest.mark.anyio
async def test_13_worst_link_wins_over_an_entry_page() -> None:
    signal = await run(GOFUNDME_ENTRY, "https://gofundme-help.test/x")
    assert (signal.outcome, signal.entry_id) == (Outcome.NOT_MATCHED, None)
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN
    assert signal.evidence["domains"] == "gofundme.com, gofundme-help.test"


@pytest.mark.anyio
async def test_14_other_suffix_of_an_entry_domain_is_not_fetched() -> None:
    http = StubHttp()
    signal = await run("https://example.net/pay/copy-seven", http=http)
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN
    assert signal.evidence["lookalike_rule"] == "same_label_other_suffix"
    assert signal.evidence["lookalike_of"] == "example.org"
    assert http.calls == []


@pytest.mark.anyio
async def test_a_redirect_through_a_lookalike_hop_is_a_lookalike() -> None:
    url = "https://www.gofundme.com/f/x"
    hops = (url, "https://gofundme-help.test/f/x", GOFUNDME_ENTRY)
    http = StubHttp({url: FetchResult(status=200, url=GOFUNDME_ENTRY, hops=hops, body=b"")})
    signal = await run(url, http=http)
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN


@pytest.mark.anyio
async def test_page_title_and_image_are_read() -> None:
    body = (
        b"<html><head><title> Example appeal </title>"
        b'<meta content="https://img.example/cover.jpg" property="og:image"></head></html>'
    )
    url = "https://my-family-relief.example/"
    signal = await run(url, http=StubHttp({url: FetchResult(200, url, (url,), body)}))
    assert signal.evidence["page_title"] == "Example appeal"
    assert signal.evidence["og_image"] == "https://img.example/cover.jpg"
    assert signal.evidence["final_url"] == url


@pytest.mark.anyio
async def test_at_most_five_links_are_checked() -> None:
    http = StubHttp()
    links = [f"https://site{n}.example/" for n in range(7)]
    signal = await run(*links, links[0], http=http)
    assert (signal.evidence["links_checked"], signal.evidence["links_skipped"]) == (5, 2)
    assert http.calls == links[:5]


@pytest.mark.anyio
async def test_payee_links_are_checked_too() -> None:
    extracted = Extracted(
        text="",
        payees=(
            Payee(kind=PayeeKind.CAMPAIGN_URL, raw="gofundme-help.example/f/x"),
            Payee(kind=PayeeKind.CASHAPP, raw="$ExampleHelp"),
        ),
    )
    signal = await link.check_link(extracted, ENTRIES, StubHttp())
    assert signal.evidence["finding"] == LinkFinding.LOOKALIKE_DOMAIN
    assert signal.evidence["links_checked"] == 1


class RecordedHttp:
    """The eval's fixture answers (E27), so the eval cases run offline."""

    async def fetch_public(self, url: str) -> FetchResult:
        answer = recorded_http_answer(url)
        final = str(answer.final_url)
        return FetchResult(answer.status, final, tuple(dict.fromkeys((url, final))), b"")


EVAL_CASES = [case for case in load_cases() if extract_regex(case.text).links]
LOOKALIKE_CASES = {"copy-07", "copy-09", "unk-06"}


@pytest.mark.anyio
@pytest.mark.parametrize("case", EVAL_CASES, ids=lambda case: case.id)
async def test_eval_links(case: EvalCase) -> None:
    signal = await link.check_link(extract_regex(case.text), load_sample_registry(), RecordedHttp())
    finding = signal.evidence["finding"]
    if case.id in LOOKALIKE_CASES:
        assert finding == LinkFinding.LOOKALIKE_DOMAIN
    elif case.bucket is Bucket.REAL:
        assert finding in (LinkFinding.ENTRY_PAGE, LinkFinding.KNOWN)
    else:
        assert finding != LinkFinding.LOOKALIKE_DOMAIN


SEEDED = list(load_registry())


@pytest.mark.anyio
@pytest.mark.parametrize("seeded", SEEDED, ids=lambda seeded: seeded.id)
async def test_every_seeded_page_is_its_own_entry_page(seeded: RegistryEntry) -> None:
    url = str(seeded.official_url)
    signal = await link.check_link(Extracted(text="", links=(url,)), SEEDED, StubHttp())
    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, seeded.id)
    known = known_domains(SEEDED)
    for payee in (payee for payee in seeded.payees if " " not in payee):
        assert link.classify_domain(payee, known).finding == LinkFinding.KNOWN, payee
