import pytest

from app.extract.regex import extract_regex
from app.extract.schema import Payee, PayeeKind

ETH = "0xAbCdEf0123456789aBcDeF0123456789AbCdEf01"
BTC_LEGACY = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
BTC_BECH32 = "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq"
TRON = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


def payees(text: str) -> list[tuple[PayeeKind, str]]:
    return [(p.kind, p.raw) for p in extract_regex(text).payees]


def test_keeps_the_original_text() -> None:
    text = "Salaam 🙏\nPlease share"
    assert extract_regex(text).text == text


def test_plain_story_has_nothing() -> None:
    result = extract_regex("Brother Yusuf lost his home. Please make dua for him 🤲")
    assert result.payees == ()
    assert result.links == ()
    assert result.amounts == ()


def test_empty_text() -> None:
    result = extract_regex("")
    assert result.payees == ()
    assert result.links == ()


def test_paypal_link_in_whatsapp_text() -> None:
    text = (
        "🚨 URGENT 🚨\nAhmed's family in Gaza needs food 🇵🇸\n\n"
        "💳 PayPal: paypal.me/AhmedHelp/25USD\nJazakAllah khair 🤲"
    )
    result = extract_regex(text)
    assert result.payees == (Payee(kind=PayeeKind.PAYPAL, raw="paypal.me/AhmedHelp/25USD"),)
    assert result.links == ("paypal.me/AhmedHelp/25USD",)


def test_paypal_com_paypalme_link() -> None:
    assert payees("Send here https://www.paypal.com/paypalme/AhmedHelp thanks") == [
        (PayeeKind.PAYPAL, "https://www.paypal.com/paypalme/AhmedHelp")
    ]


def test_paypal_email_after_label() -> None:
    result = extract_regex("PayPal: Ahmed.Help@Gmail.com\nAny amount helps")
    assert payees(result.text) == [(PayeeKind.PAYPAL, "Ahmed.Help@Gmail.com")]
    assert result.links == ()


def test_contact_email_is_not_a_payee_or_link() -> None:
    result = extract_regex("Questions? Email sister.amina@example.org")
    assert result.payees == ()
    assert result.links == ()


def test_cashtag_is_cash_app_and_dollar_amount_is_not() -> None:
    result = extract_regex("Even $10 helps!! Cash App $AhmedRelief 💚")
    assert payees(result.text) == [(PayeeKind.CASHAPP, "$AhmedRelief")]
    assert result.amounts == ("$10",)


def test_cash_app_link_gives_one_payee() -> None:
    assert payees("https://cash.app/$ahmedhelp/20") == [
        (PayeeKind.CASHAPP, "https://cash.app/$ahmedhelp/20")
    ]


def test_cash_app_label_without_dollar_sign() -> None:
    assert payees("Cash App: AhmedHelp\nVenmo too") == [(PayeeKind.CASHAPP, "Cash App: AhmedHelp")]


def test_venmo_handle_after_label() -> None:
    assert payees("Venmo: @Ahmed-Help 🙏") == [(PayeeKind.VENMO, "@Ahmed-Help")]


def test_venmo_link() -> None:
    assert payees("venmo.com/u/Ahmed_Help") == [(PayeeKind.VENMO, "venmo.com/u/Ahmed_Help")]


def test_bare_at_handle_is_not_a_payee() -> None:
    assert payees("Follow @gaza_updates on Instagram for news") == []


def test_venmo_label_needs_a_handle() -> None:
    assert payees("We take Venmo or PayPal, message me") == []


def test_crypto_wallets() -> None:
    text = (
        f"BTC: {BTC_LEGACY}\nBTC (segwit): {BTC_BECH32}\n"
        f"ETH / USDT (ERC20): {ETH}\nUSDT (TRC20): {TRON}"
    )
    assert payees(text) == [
        (PayeeKind.CRYPTO_WALLET, BTC_LEGACY),
        (PayeeKind.CRYPTO_WALLET, BTC_BECH32),
        (PayeeKind.CRYPTO_WALLET, ETH),
        (PayeeKind.CRYPTO_WALLET, TRON),
    ]


def test_bitcoin_uri_gives_the_address() -> None:
    assert payees(f"bitcoin:{BTC_BECH32}?amount=0.01") == [(PayeeKind.CRYPTO_WALLET, BTC_BECH32)]


def test_shortened_wallet_is_still_a_payee() -> None:
    assert payees("USDT wallet 0x12ab...9f3c (full one in DM)") == [
        (PayeeKind.CRYPTO_WALLET, "0x12ab...9f3c")
    ]


def test_ordinary_words_are_not_shortened_wallets() -> None:
    assert payees("Thanks...see you soon. To...be continued") == []


def test_spaced_iban_stops_before_the_next_word() -> None:
    text = "IBAN: GB82 WEST 1234 5698 7654 32\nsend what you can"
    assert payees(text) == [(PayeeKind.BANK_ACCOUNT, "GB82 WEST 1234 5698 7654 32")]


def test_iban_followed_by_a_four_letter_word_on_the_same_line() -> None:
    text = "PS92 PALS 0000 0000 0400 1234 5678 9 help them"
    assert payees(text) == [(PayeeKind.BANK_ACCOUNT, "PS92 PALS 0000 0000 0400 1234 5678 9")]


def test_unspaced_and_hyphenated_iban() -> None:
    assert payees("GB82WEST12345698765432 or ps92-pals-0000-0000-0400-1234-5678-9") == [
        (PayeeKind.BANK_ACCOUNT, "GB82WEST12345698765432"),
        (PayeeKind.BANK_ACCOUNT, "ps92-pals-0000-0000-0400-1234-5678-9"),
    ]


def test_capital_words_are_not_an_iban() -> None:
    assert payees("AB12 HELP WITH FOOD NOW") == []


def test_uk_sort_code_and_account() -> None:
    assert payees("Sort code: 20-00-00\nAcc: 12345678\nRef: Ahmed") == [
        (PayeeKind.BANK_ACCOUNT, "20-00-00 Acc: 12345678")
    ]


def test_labelled_account_number() -> None:
    assert payees("Bank Alfalah\nAccount No: 0123 4567 8901\nTitle: Ahmed") == [
        (PayeeKind.BANK_ACCOUNT, "0123 4567 8901")
    ]


def test_mobile_wallet_numbers_are_other() -> None:
    assert payees("JazzCash: 0300-1234567\nZelle: help.ahmed@example.com") == [
        (PayeeKind.OTHER, "0300-1234567"),
        (PayeeKind.OTHER, "help.ahmed@example.com"),
    ]


def test_phone_numbers_and_dates_are_not_payees() -> None:
    assert payees("Call +44 7700 900123 before 12/03/2026, 3pm") == []


@pytest.mark.parametrize(
    "link",
    [
        "https://www.gofundme.com/f/Help-Ahmed?utm_source=whatsapp&attribution_id=sl:9",
        "m.launchgood.com/campaign/water_wells#updates",
        "https://www.justgiving.com/crowdfunding/help-ahmed",
        "chuffed.org/project/gaza-family",
        "gofund.me/abc123",
        "bit.ly/3abcd",
        "https://example-charity.org/donate",
    ],
)
def test_campaign_links(link: str) -> None:
    result = extract_regex(f"Donate here 👉 {link}\nShare widely")
    assert result.payees == (Payee(kind=PayeeKind.CAMPAIGN_URL, raw=link),)
    assert result.links == (link,)


def test_trailing_punctuation_and_brackets_are_not_part_of_the_link() -> None:
    text = "(see https://www.gofundme.com/f/help-ahmed). Or gofundme.com/f/help-amina!"
    assert extract_regex(text).links == (
        "https://www.gofundme.com/f/help-ahmed",
        "gofundme.com/f/help-amina",
    )


def test_whatsapp_bold_around_a_link() -> None:
    assert extract_regex("*paypal.me/AhmedHelp*").links == ("paypal.me/AhmedHelp",)


def test_link_glued_to_emoji() -> None:
    assert extract_regex("👉paypal.me/AhmedHelp🙏").links == ("paypal.me/AhmedHelp",)


def test_invisible_characters_from_forwards_are_ignored() -> None:
    text = "PayPal:\u00a0\u200epaypal.me/AhmedHelp\u200b"
    assert payees(text) == [(PayeeKind.PAYPAL, "paypal.me/AhmedHelp")]


def test_other_links_are_links_but_not_payees() -> None:
    text = "Watch: https://youtu.be/xyz123 and instagram.com/gaza_updates"
    result = extract_regex(text)
    assert result.links == ("https://youtu.be/xyz123", "instagram.com/gaza_updates")
    assert result.payees == ()


def test_duplicate_payees_are_kept_once_in_order() -> None:
    text = "paypal.me/AhmedHelp\n$AhmedRelief\npaypal.me/AhmedHelp again"
    assert payees(text) == [
        (PayeeKind.PAYPAL, "paypal.me/AhmedHelp"),
        (PayeeKind.CASHAPP, "$AhmedRelief"),
    ]


def test_swapped_copy_keeps_both_payees() -> None:
    text = "Official: gofundme.com/f/help-ahmed\nOr faster via Cash App $HelpAhmedNow"
    assert payees(text) == [
        (PayeeKind.CAMPAIGN_URL, "gofundme.com/f/help-ahmed"),
        (PayeeKind.CASHAPP, "$HelpAhmedNow"),
    ]


def test_amounts() -> None:
    text = "Goal £20,000. Give $50 or €1,000.50. 500 USD feeds 10. Rs. 5000 or PKR 10,000"
    assert extract_regex(text).amounts == (
        "£20,000",
        "$50",
        "€1,000.50",
        "500 USD",
        "Rs. 5000",
        "PKR 10,000",
    )


@pytest.mark.parametrize(
    "text",
    ["$", "@", "http://", "IBAN:", "0x...", "💳" * 500, "a" * 10_000, "$$$ ... :// @@"],
)
def test_odd_input_never_raises(text: str) -> None:
    assert extract_regex(text).text == text
