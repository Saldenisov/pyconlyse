"""Compare two complete pytest collection reports without importing their tests.

Use uncoloured pytest output with the standard session header and short
tracebacks. The comparison is diagnostic. A candidate with any collection
errors still exits 1, even if every error was present in the reference.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Sequence


_COLLECTED = re.compile(r"\bcollected (\d+) items?(?: / (\d+) errors?)?\s*$", re.M)
_BLOCK = re.compile(r"^_+ ERROR collecting (.+?) _+$", re.M)
_CAUSE = re.compile(r"(?:^E +[^\n]*\n)+", re.M)
_END = re.compile(r"^=+ (.+) in \d+(?:\.\d+)?s(?: \([\d:]+\))? =+$")


@dataclass(frozen=True)
class Collection:
    items: int
    errors: dict[str, str]


def _relative(value: str, root: str) -> str:
    # FileNotFoundError uses repr(path), while ImportError uses the raw path.
    value = value.replace("\\\\", "/").replace("\\", "/")
    # Strip only a path prefix. An external directory may contain the same
    # components farther down its path (e.g. /backup/checkout/tools).
    return re.sub(r"""(^|['"(])""" + re.escape(root + "/"), r"\1", value)


def parse_report(text: str) -> Collection:
    """Reject partial, concatenated and ambiguous logs instead of guessing."""
    if not text.endswith("\n"):
        raise ValueError("incomplete final line in pytest report")
    roots = re.findall(r"^rootdir: (.+)$", text, re.M)
    totals = _COLLECTED.findall(text)
    if len(roots) != 1 or len(totals) != 1:
        raise ValueError("expected one pytest session with rootdir and collected item count")
    root = roots[0].strip().replace("\\", "/").rstrip("/")
    items, expected = (int(value or 0) for value in totals[0])
    footer = _END.fullmatch(text.rstrip().splitlines()[-1])
    if not root or not footer:
        raise ValueError("missing checkout root or complete pytest summary")

    errors = {}
    blocks = _BLOCK.split(text)
    for path, block in zip(blocks[1::2], blocks[2::2], strict=True):
        key = _relative(path, root)
        causes = _CAUSE.findall(block)
        if not causes or key in errors:
            raise ValueError(f"missing cause or duplicate collection report for {key}")
        # Chained exceptions have separate blocks. Preserve the final type
        # and every message line even when several errors share an end note.
        message = " ".join(line[1:].strip() for line in causes[-1].splitlines())
        if not message:
            raise ValueError(f"empty cause for {key}")
        errors[key] = _relative(message, root)

    summary = footer[1]
    count = re.search(r"\b(\d+) errors?\b", summary)
    if len(errors) != expected or int(count[1] if count else 0) != expected:
        raise ValueError("collection error count disagrees with detailed report or summary")
    if not expected:
        complete = re.fullmatch(r"(\d+) tests? collected(?:, \d+ warnings?)?", summary)
        if not complete or int(complete[1]) != items or not items:
            raise ValueError("expected a complete, nonempty --collect-only report")
    return Collection(items, errors)


def read_report(path: Path) -> Collection:
    # Windows PowerShell redirects output as UTF-16. pwsh normally uses UTF-8.
    data = path.read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return parse_report(data.decode(encoding).replace("\r\n", "\n"))


def compare(before: Collection, after: Collection) -> dict[str, dict[str, str]]:
    changes = {name: {} for name in ("resolved", "added", "changed", "persisting")}
    for path in sorted(before.errors.keys() | after.errors.keys()):
        if path not in after.errors:
            changes["resolved"][path] = before.errors[path]
        elif path not in before.errors:
            changes["added"][path] = after.errors[path]
        elif before.errors[path] != after.errors[path]:
            changes["changed"][path] = f"{before.errors[path]} -> {after.errors[path]}"
        else:
            changes["persisting"][path] = after.errors[path]
    return changes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)
    try:
        before, after = read_report(args.reference), read_report(args.candidate)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Collected items {before.items} -> {after.items}")
    print(f"Collection errors {len(before.errors)} -> {len(after.errors)}")
    for category, entries in compare(before, after).items():
        print(f"{category} ({len(entries)})")
        for path, cause in entries.items():
            print(f"  {path}\t{cause}")
    return int(bool(after.errors))


if __name__ == "__main__":
    raise SystemExit(main())
