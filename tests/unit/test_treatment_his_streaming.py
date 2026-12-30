"""Pairwise HIS optical density keeps the acquisition order and finite counts."""

import sys
import weakref
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "web" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_service import TreatmentDataService


def _opener(pairs):
    return SimpleNamespace(give_pair_maps=lambda path: iter(pairs))


@pytest.mark.parametrize("first_abs", [True, False])
@pytest.mark.parametrize("subtract_noise", [True, False])
@pytest.mark.parametrize("mode", ["individual", "averaged"])
def test_his_matches_materialized_pairs(first_abs, subtract_noise, mode):
    rng = np.random.default_rng(430)
    frames = rng.integers(-2, 100, size=(17, 2, 9, 13), dtype=np.int16)
    frames[:, 0, 0, 0] = 0
    pairs = [(SimpleNamespace(data=a.T), SimpleNamespace(data=b.T)) for a, b in frames]
    pairs[3][1].data = pairs[3][1].data.astype(float)
    pairs[3][1].data[2, :3] = [np.nan, np.inf, -np.inf]
    noise = rng.random((13, 9)) * 10 if subtract_noise else None
    service = TreatmentDataService()
    absorption, base = (0, 1) if first_abs else (1, 0)
    a = np.stack([pair[absorption].data.astype(float) for pair in pairs])
    b = np.stack([pair[base].data.astype(float) for pair in pairs])
    offset = 0 if noise is None else noise
    if mode == "averaged":
        expected = service._safe_log10_ratio(b.mean(axis=0) - offset, a.mean(axis=0) - offset)
    else:
        expected = np.zeros(a.shape[1:])
        counts = np.zeros_like(expected, dtype=int)
        for numerator, denominator in zip(b, a):
            od = service._safe_log10_ratio(numerator - offset, denominator - offset)
            valid = np.isfinite(od)
            expected[valid] += od[valid]
            counts += valid
        expected[counts == 0] = np.nan
        expected[counts > 0] /= counts[counts > 0]

    actual = service._compute_his_pair_result(_opener(pairs), Path("sample.his"), mode, first_abs, noise)
    assert actual.shape == expected.shape
    assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("mode", ["individual", "averaged"])
def test_releases_finished_pairs_before_end_of_input(mode):
    references = []

    def frames():
        for _ in range(10):
            a = np.full((2, 3), 2.0)
            b = np.full_like(a, 4.0)
            references.append(weakref.ref(a))
            yield SimpleNamespace(data=a), SimpleNamespace(data=b)
        assert sum(ref() is not None for ref in references) <= 2

    result = TreatmentDataService()._compute_his_pair_result(
        _opener(frames()), Path("sample.his"), mode, True
    )
    np.testing.assert_allclose(result, np.log10(2))


@pytest.mark.parametrize("mode", ["individual", "averaged"])
def test_his_validates_first_pair_before_reduction(mode):
    service = TreatmentDataService()
    path = Path("sample.his")
    noise = np.ones((3, 2))
    with pytest.raises(ValueError, match="No paired maps were found in selected HIS data"):
        service._compute_his_pair_result(_opener([]), path, mode, True, noise)
    frame = SimpleNamespace(data=np.ones((2, 3)))
    with pytest.raises(ValueError, match="Averaged NOISE shape does not match HIS map shape"):
        service._compute_his_pair_result(_opener([(frame, frame)]), path, mode, True, noise)


@pytest.mark.parametrize("mode", ["individual", "averaged"])
def test_late_read_error_does_not_publish_a_partial_result(monkeypatch, mode):
    def frames():
        yield SimpleNamespace(data=np.ones((2, 3))), SimpleNamespace(data=np.ones((2, 3)))
        raise OSError("Truncated HIS")

    service = TreatmentDataService()
    monkeypatch.setattr(service, "_require_path", lambda *args: Path("sample.his"))
    monkeypatch.setattr(service, "_get_opener_and_info", lambda path: (_opener(frames()), None))
    with pytest.raises(OSError, match="Truncated HIS"):
        service.calc_abs("session", {"exp_type": "HIS", "calc_mode": mode})
    assert not service.runtime_status("session")["result_ready"]

@pytest.mark.parametrize("shape", [(1, 1), (2, 3), (9, 17)])
def test_averaged_his_matches_stack_order_under_cancellation(shape):
    rng = np.random.default_rng(411)
    data = rng.standard_normal((257, 2, *shape))
    data[::8] += 1e15
    data[1::8] -= 1e15
    data[-1] += 500
    pairs = ((SimpleNamespace(data=a), SimpleNamespace(data=b)) for a, b in data)
    service = TreatmentDataService()
    expected = service._safe_log10_ratio(
        data[:, 1].copy().mean(axis=0), data[:, 0].copy().mean(axis=0)
    )
    result = service._compute_his_pair_result(
        _opener(pairs), Path("sample.his"), "averaged", True
    )
    assert result.tobytes() == expected.tobytes()


def test_averaged_his_rejects_a_broadcastable_shape_change():
    first = SimpleNamespace(data=np.ones((2, 3)))
    changed = SimpleNamespace(data=np.ones((1, 3)))
    with pytest.raises(ValueError, match="same shape"):
        TreatmentDataService()._compute_his_pair_result(
            _opener([(first, first), (changed, first)]),
            Path("sample.his"),
            "averaged",
            True,
        )


def test_individual_rejects_broadcastable_abs_and_base(tmp_path):
    full = SimpleNamespace(data=np.ones((5, 6), dtype=np.int16))
    short = SimpleNamespace(data=np.ones((1, 6), dtype=np.int16))
    service = TreatmentDataService()
    with pytest.raises(ValueError, match="same shape"):
        service._compute_his_pair_result(
            _opener([(full, full), (short, full)]), tmp_path / "source.his",
            "individual", True, np.ones((5, 6)),
        )


@pytest.mark.parametrize("with_noise", [False, True])
def test_individual_his_never_mutates_input_and_preserves_extreme_counts(with_noise):
    a = np.array([[1e-300, 1e300, 0.0], [1e-300, np.inf, np.nan]])
    b = np.array([[1e300, 1e-300, 0.0], [1e-300, 12.0, 12.0]])
    a.setflags(write=False)
    b.setflags(write=False)
    noise = np.zeros_like(a) if with_noise else None
    if noise is not None:
        noise.setflags(write=False)
    with np.errstate(all="raise"):
        result = TreatmentDataService()._compute_his_pair_result(
            _opener([(SimpleNamespace(data=a), SimpleNamespace(data=b))]),
            Path("source.his"), "individual", True, noise,
        )
    np.testing.assert_equal(result, [[600., -600., np.nan], [0., np.nan, np.nan]])
