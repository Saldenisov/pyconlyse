"""Validate an interrupted paired VD2 H5 or save its confirmed pairs to a sibling."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from vd2_paired_recovery import recover_paired  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, help="new .h5 in the source directory (default is inspection only)")
    parser.add_argument("--legacy", action="store_true", help="allow older captures without a commit counter or RAW digests")
    args = parser.parse_args()
    try:
        summary = recover_paired(args.source, args.output, legacy=args.legacy)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps({"output": str(args.output) if args.output else None, **summary}, indent=2))


if __name__ == "__main__":
    main()
