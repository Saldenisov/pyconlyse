"""Offline pass decisions and scheduling boundaries around the device worker."""

from threading import Event, Lock
from types import SimpleNamespace

import pytest
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.search_configuration import (
    normalise_search_config,
)
from DeviceServers.control.laser_pointing.search_lifecycle import (
    AxisStopUnconfirmed,
    start_search,
)
from DeviceServers.control.laser_pointing.search_schedule import (
    PassProgress,
    motor_passes,
    stage_schedules,
)


def test_staged_passes_group_both_planes_and_repeat_in_cycle_order():
    stages = [
        ("medium", [("near", ("point1", "point2"))]),
        ("sensitive", [("near", ("point1", "point3"))]),
    ]
    (plan,) = stage_schedules(stages, capture_mode=False, source_staged=False)
    assert plan.stages == stages
    config = normalise_search_config(
        {"mode": "staged", "step_schedule": [8, 3], "max_cycles": 2}
    )
    assert list(motor_passes(config)) == [(1, 8), (1, 3), (2, 8), (2, 3)]
    assert not plan.converged([], config)
    assert plan.converged([{"roundness_error_pct": 7.0}], config)
    assert not plan.converged(
        [{"roundness_error_pct": 7.0}, {"roundness_error_pct": 7.01}], config
    )


def test_source_limits_clamp_to_short_schedule_and_final_stage_requires_capture():
    stages = [(name, []) for name in ("coarse_check", "capture", "medium", "sensitive")]
    plans = list(stage_schedules(stages, capture_mode=True, source_staged=True))
    base = normalise_search_config({"mode": "source_staged", "step_schedule": [8, 3]})
    configs = [
        plan.effective_config(base, DS_LaserPointing._coupled_fast_alignment)
        for plan in plans
    ]
    assert [cfg["step_schedule"] for cfg in configs] == [[8], [8], [3], [3]]
    assert [cfg["centering_tolerance_px"] for cfg in configs] == [10, 1, 1, 1]
    assert [cfg["_allow_aperture_clearance"] for cfg in configs] == [
        True,
        True,
        True,
        False,
    ]
    assert base["step_schedule"] == [8, 3] and "_allow_aperture_clearance" not in base
    incomplete = [{"centering_passed": True, "capture_target_reached": False}]
    assert [plan.converged(incomplete, cfg) for plan, cfg in zip(plans, configs)] == [
        True,
        True,
        True,
        False,
    ]


def test_centering_progress_uses_noise_floor_and_resets_after_measurable_improvement():
    config = normalise_search_config(
        {"alignment_objective": "centering", "stagnation_pass_limit": 2}
    )
    progress = PassProgress(config)

    def verify(error):
        return progress.record(
            [
                {
                    "group": "near",
                    "centering_worst_px": error,
                    "measurement_noise_floor_px": 0.25,
                }
            ]
        )

    assert verify(5.0)["stagnant_passes"] == 0
    assert verify(4.5)["stagnant_passes"] == 1
    assert verify(4.4)["stagnant_passes"] == 0
    assert verify(4.6)["best_verification_error_px"] == 4.4
    assert not progress.stopped
    assert verify(4.1)["completed_passes"] == 5
    assert progress.stopped
    assert progress.stagnant == 2


@pytest.mark.parametrize(
    "conflict", ["worker", "publishing", "point", "pending", "unconfirmed"]
)
def test_conflicting_start_cannot_replace_worker_or_clear_stop_signal(conflict):
    c = object.__new__(DS_LaserPointing)
    c._search_lock = Lock()
    worker = SimpleNamespace(is_alive=lambda: conflict in ("worker", "publishing"))
    c._search_thread = worker
    c._point_application_thread = SimpleNamespace(is_alive=lambda: conflict == "point")
    c._unconfirmed_axis_stop = ("owis", 1) if conflict == "unconfirmed" else None
    candidate = (
        {"session_id": "previous"} if conflict in ("pending", "publishing") else {}
    )
    c._alignment_pending_reference = candidate
    c._search_stop = Event()
    c._search_stop.set()

    def start():
        return start_search(
            c, thread_factory=lambda **_: pytest.fail("unexpected worker")
        )

    if conflict in ("worker", "publishing"):
        assert start() == -1
    elif conflict == "unconfirmed":
        with pytest.raises(AxisStopUnconfirmed, match="Confirm the OWIS stop"):
            start()
    else:
        with pytest.raises(
            RuntimeError,
            match="applying an optical point|accept the completed alignment",
        ):
            start()
    assert c._search_thread is worker
    assert c._alignment_pending_reference is candidate
    assert c._search_stop.is_set()
    assert not c._search_lock.locked()


@pytest.fixture
def offline_worker():
    c = object.__new__(DS_LaserPointing)
    c.pid_groups = {"near": ("point1", "point3"), "far": ("point4", "point6")}
    c.controller_rules = {f"point{i}": {} for i in range(1, 7)}
    c.ds_dict = {"Camera": "camera"}
    c.devices = {"camera": SimpleNamespace(isgrabbing=True)}
    c._search_stop, c._search_pause = Event(), Event()
    c._search_initial_state, c._search_progress = {}, {}
    c._search_session_id, c._search_status = "offline", "running"
    c.cgc = True
    events = []
    c._record_alignment_event = lambda name, **_: events.append(name)
    c._write_alignment_journal = lambda name, **_: events.append(("journal", name))
    c._prepare_search_axes = lambda _: events.append("prepare")
    c._capture_alignment_state = lambda: {"baseline": True}
    c._apply_point = lambda point, _: events.append(("apply", point))
    c._restore_alignment_state = lambda baseline, _: events.append(
        ("restore", baseline)
    )
    c._verify_search_pairs = lambda *_: pytest.fail(
        "incomplete pass must not be verified"
    )
    c._store_pending_reference = lambda _: pytest.fail(
        "incomplete pass must not be published"
    )
    c.error = lambda message: events.append(("error", message))
    return c, events


@pytest.mark.parametrize("restore", [False, True])
def test_cancel_after_first_group_stops_before_second_group_and_verification(
    offline_worker, restore
):
    c, events = offline_worker
    c._restore_on_cancel = restore

    def optimise(group, pair, stage, cycle, step, config, origins):
        events.append((group, stage, cycle, step))
        c._search_stop.set()
        return {"group": group}

    c._optimise_group = optimise
    c._automatic_search_worker(normalise_search_config({"mode": "staged"}))
    assert events == [
        ("journal", "search_started"),
        "prepare",
        "search_started",
        ("apply", "point1"),
        ("near", "medium", 1, 10.0),
        ("restore", {"baseline": True}) if restore else "search_cancelled_keep_current",
        ("journal", "search_finished"),
    ]
    assert not c.cgc


def test_missing_baseline_blocks_optical_motion_and_publication(offline_worker):
    c, events = offline_worker

    def unavailable():
        raise RuntimeError("position readback missing")

    c._capture_alignment_state = unavailable
    c._optimise_group = lambda *_: pytest.fail("unexpected motion")
    c._automatic_search_worker(normalise_search_config({}))
    assert events == [
        ("journal", "search_started"),
        "prepare",
        "search_failed",
        ("error", "Automatic laser-pointing search failed: position readback missing"),
        ("journal", "search_finished"),
    ]
    assert c._search_status == "error: position readback missing"
    assert not c.cgc
