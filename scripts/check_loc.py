"""Enforce the project bar: the test suite must be larger than the implementation.

Counts non-blank physical lines. Exits non-zero when tests <= impl.

    python scripts/check_loc.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def count(paths):
    return sum(
        1
        for path in paths
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def main() -> int:
    impl_files = sorted((ROOT / "mincore").glob("*.py"))
    test_files = sorted((ROOT / "tests").rglob("*.py"))
    impl = count(impl_files)
    tests = count(test_files)

    print("impl LOC:")
    for path in impl_files:
        print(f"  {count([path]):>5}  {path.relative_to(ROOT)}")
    print(f"  {impl:>5}  total")
    print(f"tests LOC: {tests}")
    print(f"ratio: {tests / impl:.2f}x")

    if tests <= impl:
        print(f"FAIL: tests ({tests}) must exceed impl ({impl})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
