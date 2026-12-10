from app.checks.signals import CheckName, LinkFinding, Outcome, Signal


def test_link_findings_are_listed_worst_first() -> None:
    assert [finding.value for finding in LinkFinding] == [
        "lookalike_domain",
        "bad_scheme",
        "blocked_address",
        "page_missing",
        "shortener",
        "fetch_failed",
        "unknown_domain",
        "known",
        "entry_page",
    ]


def test_worst_finding_is_the_first_in_order() -> None:
    order = list(LinkFinding)
    findings = [LinkFinding.KNOWN, LinkFinding.FETCH_FAILED, LinkFinding.ENTRY_PAGE]
    assert min(findings, key=order.index) is LinkFinding.FETCH_FAILED


def test_a_finding_fits_signal_evidence() -> None:
    signal = Signal(
        check=CheckName.LINK,
        outcome=Outcome.NOT_MATCHED,
        reason="A link goes to an address that is not allowed.",
        evidence={"finding": LinkFinding.BLOCKED_ADDRESS},
    )
    assert signal.evidence["finding"] == LinkFinding.BLOCKED_ADDRESS
    assert signal.model_dump(mode="json")["evidence"]["finding"] == "blocked_address"
