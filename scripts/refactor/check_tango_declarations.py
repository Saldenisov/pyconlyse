"""Compare DS class declarations with a Git revision without importing device code."""

import argparse
import ast
from collections import defaultdict
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]


def declarations(source, filename):
    """Include class settings, signatures, decorators and base classes, ignoring method bodies."""
    result = defaultdict(list)
    for cls in ast.parse(source, filename=filename).body:
        if not isinstance(cls, ast.ClassDef) or not cls.name.startswith("DS_"):
            continue
        members, cls.body = cls.body, []
        result[cls.name].append(ast.dump(cls))
        for node in members:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node.body = []
                name = node.name
            elif isinstance(node, ast.Assign):
                name = ", ".join(ast.unparse(target) for target in node.targets)
            elif isinstance(node, ast.AnnAssign):
                name = ast.unparse(node.target)
            else:
                continue
            result[f"{cls.name}.{name}"].append(ast.dump(node))
    return dict(result)


def compare(before, after, filename):
    original = declarations(before, filename)
    current = declarations(after, filename)
    if not original and not current:
        raise ValueError(f"{filename} contains no top-level DS_ class")
    return [key for key in sorted(original.keys() | current.keys()) if original.get(key) != current.get(key)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="HEAD", help="Git revision to compare with the working files")
    parser.add_argument("files", nargs="+", type=Path, help="DS Python files relative to the repository root")
    args = parser.parse_args()
    base = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", args.base + "^{commit}"], cwd=ROOT, text=True,
    ).strip()
    failed = False
    for target in args.files:
        path = (ROOT / target).resolve()
        name = path.relative_to(ROOT).as_posix()
        before = subprocess.check_output(["git", "show", f"{base}:{name}"], cwd=ROOT)
        changes = compare(before, path.read_bytes(), name)
        if changes:
            failed = True
            print(f"{name} changed declarations: {', '.join(changes)}")
        else:
            print(f"{name} unchanged declarations")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
