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
