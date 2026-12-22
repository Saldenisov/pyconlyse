"""Check or publish missing metadata for a finalized V0 Tango or VD2 paired run."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web/backend")]

from recording_metadata_recovery import reconcile_metadata  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check-project", action="store_true", help="compare local project history without writing")
    actions.add_argument("--publish", action="store_true", help="create a verified JSON sibling without overwriting files")
    args = parser.parse_args()
    try:
        report = reconcile_metadata(args.source, publish=args.publish, check_project=args.check_project)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, IndexError, AttributeError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
