"""I/O, freshness and ownership of Data Treatment selection previews."""

import os
import sys
import weakref
from pathlib import Path

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService
from utilities.dataio import ASCIIOpener


def _dat(path, offset=0, transpose=False):
    data = np.arange(12.0).reshape(4, 3) + offset
    table = np.zeros((5, 4))
    table[1:, 0] = [680, 620, 520, 390]
    table[0, 1:] = [-2, 0, 1]
    table[1:, 1:] = data
    np.savetxt(path, table.T if transpose else table, fmt="%08.2f")
    return data


@pytest.fixture
def tables(monkeypatch):
    references = []
    load = np.loadtxt

    def track(*args, **kwargs):
        table = load(*args, **kwargs)
        references.append(weakref.ref(table))
        return table

    monkeypatch.setattr(np, "loadtxt", track)
    return references


@pytest.mark.parametrize("transpose", [True, False])
def test_one_dat_read_for_metadata_and_independent_maps(tmp_path, tables, transpose):
    path = tmp_path / "signal.dat"
    data = _dat(path, transpose=transpose)
    opener = ASCIIOpener()
    info = opener.read_critical_info(path)
    measurement, _ = opener.read_map(path)
    measurement.data[0, 0] = -1
    measurement.wavelengths[0] = 900
    fresh, _ = opener.read_map(path, 0)
    assert len(tables) == 1
    np.testing.assert_equal(fresh.data, data)
    assert fresh.wavelengths[0] == info.wavelengths[0] == 680
    assert info.timedelays.base is None and info.wavelengths.base is None


def test_replacing_same_dat_invalidates_data_and_axes(tmp_path):
    path = tmp_path / "input.dat"
    _dat(path)
    opener = ASCIIOpener()
    opener.read_map(path)
    previous = path.stat()
    new = tmp_path / "other.dat"
    new_data = _dat(new, 40)
    new.write_bytes(new.read_bytes().replace(b"00680.00", b"00730.00"))
    os.utime(new, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert new.stat().st_size == previous.st_size
    new.replace(path)
    fresh, _ = opener.read_map(path)
    np.testing.assert_equal(fresh.data, new_data)
    assert fresh.wavelengths[0] == 730
    assert opener.paths[path].wavelengths[0] == 730


def test_dat_metadata_does_not_pin_old_tables(tmp_path, tables):
    opener = ASCIIOpener()
    for i in range(10):
        path = tmp_path / f"{i}.dat"
        _dat(path, i)
        opener.read_map(path)
    assert sum(ref() is not None for ref in tables) <= 1
    assert len(opener.paths) == 10
    instance = weakref.ref(opener)
    del opener
    assert instance() is None
    assert not any(ref() is not None for ref in tables)


def test_dat_preview_validation_and_selections_share_one_parse(tmp_path, tables):
    path = tmp_path / "signal.dat"
    _dat(path)
    service = TreatmentDataService()
    service.validate_dat_preview(path)
    for i in range(3):
        result = service.get_selection_view(
            {
                "active_data_type": "DAT",
                "dat_preview_path": str(path),
                "selection": {"x1": i, "x2": i + 1},
            },
            session_id="s",
        )
        assert result["kinetics"]["y"] == [3 * i, 3 * i + 1, 3 * i + 2]
    assert len(tables) == 1


def test_strict_preview_cannot_inherit_legacy_header_or_invalid_axis(tmp_path):
    path = tmp_path / "signal.dat"
    _dat(path)
    service = TreatmentDataService()
    path.write_bytes(b"old header\n" + path.read_bytes())
    legacy, _ = service._get_opener(path).read_map(path)
    assert legacy.data.shape == (4, 3)
    with pytest.raises(ValueError, match="Could not parse OD DAT"):
        service.validate_dat_preview(path)
    _dat(path)
    path.write_bytes(path.read_bytes().replace(b"00620.00", b"00900.00"))
    with pytest.raises(ValueError, match="monotonic"):
        service.validate_dat_preview(path)


def test_dat_over_budget_is_not_retained(tmp_path, tables):
    path = tmp_path / "signal.dat"
    _dat(path)
    opener = ASCIIOpener()
    opener._max_table_bytes = 8
    for _ in range(2):
        measurement, _ = opener.read_map(path)
        assert measurement.data.shape == (4, 3)
    assert len(tables) == 2
    assert not any(ref() is not None for ref in tables)
