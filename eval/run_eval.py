import sys
from pathlib import Path

TEST_SET_DIR = Path(__file__).parent / "test_set"


def main() -> int:
    case_files = sorted(TEST_SET_DIR.glob("*.json"))
    sys.stdout.write(f"eval: {len(case_files)} cases in {TEST_SET_DIR.name}/\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
