"""Plan section 9.6: the payee rows mark only the characters that differ, like with like."""

from app.intake.compare import payee_rows


def marked(pieces: list[tuple[str, bool]]) -> list[str]:
    return [text for text, differs in pieces if differs]


def joined(pieces: list[tuple[str, bool]]) -> str:
    return "".join(text for text, _ in pieces)


def test_two_web_addresses_mark_only_the_part_that_differs() -> None:
    appeal, verified, differs = payee_rows("example.net/help", "example.org/help")

    assert marked(appeal) == ["net"] and marked(verified) == ["org"]
    assert joined(appeal) == "example.net/help" and joined(verified) == "example.org/help"
    assert differs


def test_a_one_digit_swap_in_the_last_four_marks_that_digit() -> None:
    appeal, verified, differs = payee_rows(
        "a bank account ending 1234", "a bank account ending 1294"
    )

    assert marked(appeal) == ["3"] and marked(verified) == ["9"]
    assert joined(appeal) == "a bank account ending 1234"
    assert differs


def test_a_bank_account_against_a_web_address_is_not_marked() -> None:
    appeal, verified, differs = payee_rows("a bank account ending 1234", "example.org/help")

    assert appeal == [("a bank account ending 1234", False)]
    assert verified == [("example.org/help", False)]
    assert differs


def test_identical_values_give_no_marks_and_no_difference() -> None:
    appeal, verified, differs = payee_rows("www.Example.org/help/", "example.org/help")

    assert not marked(appeal) and not marked(verified)
    assert not differs


def test_other_kinds_are_shown_as_given_and_never_marked() -> None:
    appeal, verified, differs = payee_rows("@example-copier on Venmo", "@example-fund on Venmo")

    assert appeal == [("@example-copier on Venmo", False)]
    assert verified == [("@example-fund on Venmo", False)]
    assert differs


def test_a_stray_matching_letter_does_not_split_a_web_mark() -> None:
    """A lone "n" shared by "net" and "fund" is chance, not a match, so the mark stays whole."""
    appeal, verified, _ = payee_rows("example.net", "example.org/demo/surgery-fund")

    assert appeal == [("example.", False), ("net", True)]
    assert verified == [("example.", False), ("org/demo/surgery-fund", True)]
