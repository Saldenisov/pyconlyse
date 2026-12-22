import pytest

from scripts.refactor.check_tango_declarations import compare


SOURCE = """
raise AssertionError("this code must never run")

class DS_Example(Device):
    period = device_property(dtype=int, default_value=10)

    @command(dtype_in=int, dtype_out=str)
    def Move(self, position):
        return "ok"

    @attribute(dtype=float)
    def current(self):
        return 2.0
"""


def test_ignores_body_and_formatting_without_import():
    changed = SOURCE.replace('return "ok"', "return delegate(position)").replace("period =", "period=")
    assert compare(SOURCE, changed, "device.py") == []


@pytest.mark.parametrize(("old", "new", "member"), [
    ("Device", "OtherDevice", ""),
    ("default_value=10", "default_value=20", ".period"),
    ("dtype_in=int", "dtype_in=float", ".Move"),
    ("self, position", "self, position, mode", ".Move"),
    ("attribute(dtype=float)", "attribute(dtype=int)", ".current"),
])
def test_reports_class_and_member_contract_changes(old, new, member):
    assert compare(SOURCE, SOURCE.replace(old, new), "device.py") == ["DS_Example" + member]


def test_no_false_success_for_wrong_file_or_missing_device():
    with pytest.raises(ValueError, match="no top-level DS_"):
        compare("pass", "pass", "empty.py")
    assert compare(SOURCE, "", "removed.py") == [
        "DS_Example", "DS_Example.Move", "DS_Example.current", "DS_Example.period",
    ]
