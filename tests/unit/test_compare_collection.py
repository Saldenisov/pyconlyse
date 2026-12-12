"""A disappearing import is meaningful only in a complete pytest report."""

import pytest

from scripts.refactor.compare_collection import compare, main, parse_report


def report(errors=(), *, root="D:/candidate", items=12):
    count = len(errors)
    lines = [
        "===== test session starts =====",
        f"rootdir: {root}",
        f"collecting ... collected {items} items" + (f" / {count} errors" if count else ""),
    ]
    for path, cause in errors:
        lines += [f"___ ERROR collecting {path} ___", "Traceback:", f"E   {cause}"]
    summary = f"{items} tests collected"
    if count:
        lines.append(f"!!! Interrupted: {count} errors during collection !!!")
        summary += f", {count} errors"
    return "\n".join([*lines, f"==== {summary} in 32.65s ====", ""])


def test_normalizes_checkout_paths_but_preserves_missing_dependency_identity():
    def failures(root):
        return [
            ("tests/a.py", f"FileNotFoundError: [Errno 2] No such file: {root!r}"),
            ("tests/b.py", f"ImportError: cannot import name 'A' from 'b' ({root})"),
        ]

    before = parse_report(report(failures(r"C:\old\tools\b.py"), root=r"C:\old"))
    after = parse_report(report(failures("/tmp/new/tools/b.py"), root="/tmp/new"))
    assert compare(before, after)["persisting"] == {
        "tests/a.py": "FileNotFoundError: [Errno 2] No such file: 'tools/b.py'",
        "tests/b.py": "ImportError: cannot import name 'A' from 'b' (tools/b.py)",
    }


def test_equal_counts_can_mask_a_new_file_and_a_different_missing_import():
    one = "ModuleNotFoundError: No module named 'alpha'"
    two = "ModuleNotFoundError: No module named 'beta'"
    before = parse_report(report([("a.py", one), ("b.py", one), ("c.py", one)]))
    after = parse_report(report([("b.py", one), ("c.py", two), ("d.py", one)]))
    assert compare(before, after) == {
        "resolved": {"a.py": one},
        "persisting": {"b.py": one},
        "changed": {"c.py": f"{one} -> {two}"},
        "added": {"d.py": one},
    }


def test_external_paths_containing_the_checkout_name_remain_distinct():
    def failure(folder):
        error = f"FileNotFoundError: '{folder}/missing.py'"
        return parse_report(report([("a.py", error)], root="/checkout"))

    before = failure("/backup/checkout")
    after = failure("/backup")
    assert before.errors["a.py"] == "FileNotFoundError: '/backup/checkout/missing.py'"
    assert "a.py" in compare(before, after)["changed"]


def test_last_exception_retains_the_filename_before_a_shared_note():
    def failure(filename):
        chain = "KeyError: setup\nTraceback:\nE   FileNotFoundError: " + filename
        return parse_report(report([("a.py", chain + "\nE   Review setup")]))

    before = failure("alpha.json")
    assert before.errors["a.py"] == "FileNotFoundError: alpha.json Review setup"
    assert "a.py" in compare(before, failure("beta.json"))["changed"]


def test_regular_interrupted_pytest_footer_is_accepted():
    text = report([("a.py", "ImportError: x")]).replace(
        "12 tests collected, 1 errors in 32.65s", "7 warnings, 1 error in 106.52s (0:01:46)"
    )
    assert parse_report(text).errors == {"a.py": "ImportError: x"}


_ERROR = report([("test.py", "ImportError: missing")])


@pytest.mark.parametrize("text", [
    "",
    report(items=0),
    report() + report(),
    report().rstrip("=\n") + "=",
    report().replace("12 tests collected", "11 tests collected"),
    report().replace("12 tests collected", "12 passed"),
    _ERROR.split("Interrupted")[0],
    _ERROR.replace("E   ImportError", "ImportError"),
    _ERROR.replace("1 errors in", "2 errors in"),
    _ERROR.replace(" / 1 errors", ""),
    report([("a.py", "ImportError: x"), ("a.py", "ImportError: y")]),
])
def test_invalid_or_incomplete_capture_is_never_a_clean_result(text):
    with pytest.raises(ValueError):
        parse_report(text)


def test_cli_refuses_unreadable_input_and_keeps_known_failures_red(tmp_path, capsys):
    old, new = tmp_path / "old.log", tmp_path / "new.log"
    old.write_text(_ERROR, encoding="utf-16")
    args = [str(old), str(new)]
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    new.write_text(_ERROR, encoding="utf-8-sig")
    assert main(args) == 1
    assert "persisting (1)" in capsys.readouterr().out
    new.write_text(report(), encoding="utf-8")
    assert main(args) == 0
    assert "resolved (1)" in capsys.readouterr().out
