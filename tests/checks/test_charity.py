"""C5 charity register lookup (plan section 7.7), against saved register pages, no network.

The pages in fixtures/charity/ are trimmed copies of the Charity Commission register, Crown
copyright, reused under the Open Government Licence v3.0.
"""

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.checks.charity import (
    REGISTER_HOST,
    REGISTER_NAME,
    RegisterHttp,
    check_charity,
    find_number,
)
from app.checks.signals import CheckName, Outcome, Signal
from app.extract.regex import extract_regex
from app.shared.http import BlockedAddress, FetchError, FetchResult

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "charity"
REGISTER = f"https://{REGISTER_HOST}/en/charity-search/-/"


def search_url(number: str) -> str:
    return f"{REGISTER}results/page/1/delta/20/keywords/{number}"


def contact_url(organisation: str) -> str:
    return f"{REGISTER}charity-details/{organisation}/contact-information"


@dataclass(frozen=True)
class Charity:
    name: str
    number: str
    organisation: str
    website: str


CHARITIES = [
    Charity("Islamic Relief Worldwide", "328158", "328158", "http://www.islamic-relief.org"),
    Charity("Muslim Aid", "1176462", "5103301", "http://www.muslimaid.org"),
    Charity("Human Appeal", "1154288", "5038915", "http://www.humanappeal.org.uk"),
    Charity("Penny Appeal", "1128341", "4040078", "http://www.pennyappeal.org"),
    Charity("Muslim Hands", "1105056", "4009565", "http://www.muslimhands.org.uk"),
]
BY_NUMBER = {charity.number: charity for charity in CHARITIES}
HUMAN_APPEAL, PENNY_APPEAL, MUSLIM_AID = (
    BY_NUMBER["1154288"],
    BY_NUMBER["1128341"],
    BY_NUMBER["1176462"],
)
ISLAMIC_RELIEF = BY_NUMBER["328158"]


def saved(name: str) -> bytes:
    return (FIXTURES / f"{name}.html").read_bytes()


def saved_pages() -> dict[str, tuple[int, bytes]]:
    pages = {search_url("9999999"): (200, saved("9999999-search"))}
    for charity in CHARITIES:
        pages[search_url(charity.number)] = (200, saved(f"{charity.number}-search"))
        pages[contact_url(charity.organisation)] = (200, saved(f"{charity.number}-contact"))
    return pages


@dataclass
class Register:
    """Answers from saved pages; an unknown address or a set error raises FetchError."""

    pages: dict[str, tuple[int, bytes]] = field(default_factory=saved_pages)
    error: FetchError | None = None
    asked: list[str] = field(default_factory=list[str])

    async def fetch_public(self, url: str) -> FetchResult:
        self.asked.append(url)
        if self.error is not None or url not in self.pages:
            raise self.error or FetchError(url)
        status, body = self.pages[url]
        return FetchResult(status=status, url=url, hops=(url,), body=body)


async def check(text: str, register: Register | None = None) -> Signal:
    return await check_charity(extract_regex(text), RegisterHttp(register or Register()))


@pytest.mark.parametrize("charity", CHARITIES, ids=lambda charity: charity.number)
async def test_1_to_5_each_charity_on_its_own_website_is_matched(charity: Charity) -> None:
    signal = await check(f"Registered charity number {charity.number}. Give at {charity.website}")

    assert signal.check is CheckName.CHARITY
    assert signal.outcome is Outcome.MATCHED
    assert {key: signal.evidence[key] for key in ("registered", "number", "website")} == {
        "registered": True,
        "number": charity.number,
        "website": charity.website,
    }
    assert signal.evidence["charity_name"] == charity.name.title()
    assert signal.evidence["organisation_number"] == charity.organisation
    assert signal.evidence["register_name"] == REGISTER_NAME
    assert signal.evidence["site_matched"] is True
    assert (signal.entry_id, signal.score) == (None, None)


async def test_the_bare_domain_matches_the_www_site_the_register_lists() -> None:
    signal = await check(f"Charity number {HUMAN_APPEAL.number}. https://humanappeal.org.uk/")
    assert signal.outcome is Outcome.MATCHED


async def test_6_a_number_not_on_the_register_is_not_registered() -> None:
    signal = await check("Registered charity number 9999999. Donate: https://example.org/x")

    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["registered"] is False
    assert signal.reason == "Charity number 9999999 is not on the Charity Commission register."


async def test_7_a_payment_link_on_another_site_is_not_matched() -> None:
    text = f"Charity number {HUMAN_APPEAL.number}. https://humanappeal-gaza.example/give"
    signal = await check(text)

    assert signal.outcome is Outcome.NOT_MATCHED
    assert (signal.evidence["registered"], signal.evidence["site_matched"]) == (True, False)
    assert signal.evidence["link_domains"] == "humanappeal-gaza.example"


async def test_8_a_bank_account_keeps_a_real_charity_from_matching() -> None:
    text = (
        f"Registered charity number {PENNY_APPEAL.number}. Give at {PENNY_APPEAL.website}"
        " Sort code 40-07-12 account 11597698"
    )
    signal = await check(text)

    assert signal.outcome is Outcome.NOT_MATCHED
    assert (signal.evidence["registered"], signal.evidence["site_matched"]) == (True, False)


async def test_8b_a_paypal_email_keeps_a_real_charity_from_matching() -> None:
    text = (
        f"Registered charity number {PENNY_APPEAL.number}. Give at {PENNY_APPEAL.website}"
        " PayPal to example.copier@example.com"
    )
    signal = await check(text)

    assert signal.outcome is Outcome.NOT_MATCHED
    assert (signal.evidence["registered"], signal.evidence["site_matched"]) == (True, False)


async def test_9_no_link_or_payee_is_registered_but_not_matched() -> None:
    signal = await check(f"Muslim Aid water appeal. Registered charity no. {MUSLIM_AID.number}")

    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["registered"] is True
    assert (signal.evidence["link_domains"], signal.evidence["site_matched"]) == ("", False)


async def test_10_no_number_is_no_input_with_no_fetch() -> None:
    register = Register()
    signal = await check("Muslim Aid water appeal, please give", register)

    assert signal.outcome is Outcome.NO_INPUT
    assert signal.evidence["no_input_reason"] == "no_number"
    assert register.asked == []


async def test_11_a_fetch_error_fails_closed() -> None:
    signal = await check(
        f"Registered charity number {ISLAMIC_RELIEF.number}", Register(error=FetchError("down"))
    )

    assert signal.outcome is Outcome.TIMED_OUT
    assert signal.evidence["error"] == "register_unreachable"


async def test_12_a_403_fails_closed() -> None:
    register = Register()
    register.pages[search_url(ISLAMIC_RELIEF.number)] = (403, b"")

    signal = await check(f"Registered charity number {ISLAMIC_RELIEF.number}", register)

    assert (signal.outcome, signal.evidence["error"]) == (Outcome.TIMED_OUT, "register_unreachable")


async def test_13_a_page_with_no_results_table_is_a_changed_layout_not_not_found() -> None:
    register = Register()
    register.pages[search_url(ISLAMIC_RELIEF.number)] = (200, b"<html><title>Sorry</title></html>")

    signal = await check(f"Registered charity number {ISLAMIC_RELIEF.number}", register)

    assert signal.outcome is Outcome.TIMED_OUT


async def test_14_a_contact_page_for_another_charity_fails_closed() -> None:
    register = Register()
    register.pages[contact_url(HUMAN_APPEAL.organisation)] = (200, saved("1128341-contact"))

    signal = await check(f"Charity number {HUMAN_APPEAL.number}. {HUMAN_APPEAL.website}", register)

    assert signal.outcome is Outcome.TIMED_OUT


async def test_15_a_number_only_mentioned_in_another_row_is_not_found() -> None:
    """Built by hand: the keyword search returns Human Appeal's row for a number in its text."""
    register = Register()
    register.pages[search_url("1234567")] = (200, saved("1154288-search"))

    signal = await check("Registered charity number 1234567. https://example.org/give", register)

    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["registered"] is False
    assert register.asked == [search_url("1234567")]


async def test_16_a_scottish_number_is_out_of_scope() -> None:
    signal = await check("Scottish charity number SC012345. Give at https://example.org/x")

    assert signal.outcome is Outcome.NO_INPUT
    assert signal.evidence["no_input_reason"] == "no_number"


@pytest.mark.parametrize(
    ("text", "number", "found"),
    [
        ("Registered charity number 328158", "328158", 1),
        ("Registered charity no. 1176462", "1176462", 1),
        ("Charity number 1154288", "1154288", 1),
        ("UK registered charity 1128341", "1128341", 1),
        ("charity reg: 1105056", "1105056", 1),
        ("Charity registration 1105056 and charity number 328158", "1105056", 2),
        ("Charity number 12345678", None, 0),
        ("Registered charity in England and Wales no 1105056", "1105056", 1),
        ("A charity registered in England and Wales (1128341)", "1128341", 1),
        ("Registered Charity No. 1105056 (England & Wales)", "1105056", 1),
        ("Charity No.1105056", "1105056", 1),
        ("Registered charity in the UK. Call 07700 900123", None, 0),
        ("Registered charity in the UK. Ref 1105056", None, 0),
        ("Our charity, number one in Gaza, 1234567 meals", None, 0),
        ("We are a registered charity and have helped 1234567 people", None, 0),
        ("Registered charity for orphans since 2009, 1234567 meals served", None, 0),
        ("Registered with the Charity Commission, charity no. 1176462", "1176462", 1),
        ("Our registered charity number is 328158", "328158", 1),
        ("charity registered under number 1154288", "1154288", 1),
        ("Charity Commission number 1176462", "1176462", 1),
        ("Approved by the Charity Commission in 2009, 1234567 meals", None, 0),
        ("Call 0161 225 0225 for the charity", None, 0),
        ("charity notice 123456", None, 0),
    ],
)
def test_the_number_is_read_after_a_charity_label(
    text: str, number: str | None, found: int
) -> None:
    assert find_number(text) == (number, found)


async def test_two_numbers_use_the_first_and_count_both() -> None:
    signal = await check(
        f"Charity number {HUMAN_APPEAL.number}, formerly charity number 1234567."
        f" {HUMAN_APPEAL.website}"
    )
    assert signal.outcome is Outcome.MATCHED
    assert signal.evidence["numbers_found"] == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/",
        f"https://{REGISTER_HOST}.example/",
        f"http://{REGISTER_HOST}/en/charity-search",
        f"https://evil.example/?next=https://{REGISTER_HOST}/",
    ],
)
async def test_18_the_register_client_fetches_only_the_register(url: str) -> None:
    inner = Register()
    with pytest.raises(BlockedAddress):
        await RegisterHttp(inner).fetch_public(url)
    assert inner.asked == []


async def test_18b_a_redirect_off_the_register_fails_closed() -> None:
    @dataclass
    class Redirected:
        async def fetch_public(self, url: str) -> FetchResult:
            hops = (url, "https://elsewhere.example/page")
            return FetchResult(status=200, url=hops[-1], hops=hops, body=b"")

    signal = await check_charity(
        extract_regex(f"Registered charity number {ISLAMIC_RELIEF.number}"),
        RegisterHttp(Redirected()),
    )

    assert (signal.outcome, signal.evidence["error"]) == (Outcome.TIMED_OUT, "register_unreachable")


async def test_a_row_that_is_not_registered_is_not_registered() -> None:
    """Built by hand from Human Appeal's saved row: the search could one day list removed ones."""
    register = Register()
    removed = saved("1154288-search").replace(b">Registered<", b">Removed<")
    register.pages[search_url(HUMAN_APPEAL.number)] = (200, removed)

    signal = await check(f"Charity number {HUMAN_APPEAL.number}. {HUMAN_APPEAL.website}", register)

    assert signal.outcome is Outcome.NOT_MATCHED
    assert signal.evidence["registered"] is False
    assert register.asked == [search_url(HUMAN_APPEAL.number)]
