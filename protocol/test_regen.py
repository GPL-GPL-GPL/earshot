#!/usr/bin/env python3
"""Drift guard: the checked-in protocol/gen/ files must match a fresh regen.

Regenerates gen/ts/protocol.ts + gen/py/protocol.py from
earshot.protocol.json into a temp dir and byte-diffs them against the
checked-in copies. Fails (exit 1, unified diff printed) on any drift —
i.e. someone edited the schema without rerunning protocol/generate.ps1,
or hand-edited a generated file.

Runnable standalone (`python protocol/test_regen.py`) or under pytest.
Stdlib only.
"""

from __future__ import annotations

import difflib
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate  # noqa: E402  (sibling module, path-injected above)

GENERATED_FILES = ("ts/protocol.ts", "py/protocol.py")


def drift() -> list[str]:
    """Return one problem string per drifted/missing file; empty = green."""
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        fresh_root = Path(td)
        generate.generate(generate.load_schema(), fresh_root)
        for rel in GENERATED_FILES:
            checked = HERE / "gen" / rel
            fresh = fresh_root / rel
            if not checked.is_file():
                problems.append(
                    f"missing checked-in file: {checked} (run protocol/generate.ps1)"
                )
                continue
            checked_text = checked.read_text(encoding="utf-8")
            fresh_text = fresh.read_text(encoding="utf-8")
            if checked_text == fresh_text:
                continue
            diff = "".join(
                difflib.unified_diff(
                    checked_text.splitlines(keepends=True),
                    fresh_text.splitlines(keepends=True),
                    fromfile=f"checked-in gen/{rel}",
                    tofile=f"freshly generated gen/{rel}",
                )
            )
            problems.append(f"gen/{rel} has drifted from earshot.protocol.json:\n{diff}")
    return problems


def test_generated_code_is_current() -> None:
    problems = drift()
    assert not problems, (
        "generated protocol types drifted; rerun protocol/generate.ps1 and commit:\n\n"
        + "\n\n".join(problems)
    )


def main() -> int:
    problems = drift()
    if problems:
        for p in problems:
            print(p, file=sys.stderr)
        print(
            "\nFAIL: generated protocol types drifted; rerun protocol/generate.ps1 "
            "and commit the result.",
            file=sys.stderr,
        )
        return 1
    print(f"OK: protocol/gen is current with earshot.protocol.json ({len(GENERATED_FILES)} files).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
