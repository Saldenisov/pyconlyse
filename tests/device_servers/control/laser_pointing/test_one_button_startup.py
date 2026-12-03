"""Software-only contracts for startup, fixed input apertures and screen routing."""
from threading import Event
from types import SimpleNamespace

import pytest

from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


def prepared_controller(failing_role=None):
    c = object.__new__(DS_LaserPointing)
    events = []
    groups = {"group1": ("ActuatorX1", "ActuatorY1"), "group2": ("ActuatorX2", "ActuatorY2")}
    axes = {}
    for role in sum(groups.values(), ()):
        axis = SimpleNamespace(state="STANDBY", hardware_connection_state="CONNECTED",
                               initialization_state="NOT_REQUESTED", hardware_lifecycle_status="discovered")

        def turn_on(role=role, axis=axis):
            events.append(("prepare", role))
            if role == failing_role:
                axis.state = "FAULT"
                axis.initialization_state = "FAILED"
                axis.hardware_connection_state = "DISCONNECTED"
                return "USB unavailable"
            axis.state = "ON"
            axis.initialization_state = "SUCCEEDED"
            axis.hardware_connection_state = "READY"
            return 0

        axis.turn_on = turn_on
        axes[role] = axis
    c._actuator_roles_for_group = groups.__getitem__
    c._device_for_role = axes.__getitem__
    c._raise_if_cancelled = lambda: None
    c._search_progress = {}
    return c, events, axes


def test_search_prepares_only_selected_mounts_once_and_skips_ready_axes():
    c, events, _ = prepared_controller()
    stages = [("medium", [("group1", ("point1", "point2"))]),
              ("sensitive", [("group1", ("point1", "point3"))])]
    c._prepare_search_axes(stages)
    c._prepare_search_axes(stages)
    assert events == [("prepare", "ActuatorX1"), ("prepare", "ActuatorY1")]


def test_preparation_stops_on_first_failed_axis_without_initialising_other_mirrors():
    c, events, _ = prepared_controller("ActuatorX1")
    with pytest.raises(RuntimeError, match="ActuatorX1 did not initialise"):
        c._prepare_search_axes([("sensitive", [("group1", ("point1", "point3")),
                                               ("group2", ("point4", "point6"))])])
    assert events == [("prepare", "ActuatorX1")]
    assert c._actuator_initialization_status["phase"] == "failed"


def test_preparation_never_reinitialises_an_already_moving_axis():
    c, events, axes = prepared_controller()
    axes["ActuatorX1"].state = "MOVING"
    with pytest.raises(RuntimeError, match="already moving"):
        c._prepare_search_axes([("sensitive", [("group1", ("point1", "point3"))])])
    assert events == []


def test_numbered_points_keep_both_main_apertures_while_d3_and_plane_change():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {}
    c._raise_if_cancelled = lambda: None
    c._active_point = ""
    c._actuator_initialization_status = {}
    c.controller_rules = {f"point{n}": {
        "MainLaserDiaphragm1": 100 if n == 1 else 9.2,
        "MainLaserDiaphragm2": 100 if n == 1 else 80,
        "CrimpingDiaphragm1": 20,
        "CrimpingDiaphragm2": [15, 10, 5][(n - 1) % 3],
        "TranslationStage1": (3, 0 if n < 4 else -700),
    } for n in range(1, 7)}
    moves = []
    c._device_for_role = lambda role: role
    c._move_single_axis = lambda role, target, _config: moves.append((role, target))
    c._move_multi_axis = lambda role, target, _config: moves.append((role, target))
    for name in ["point1", "point3", "point6"]:
        c._apply_point(name, {})
    assert not any(role.startswith("MainLaserDiaphragm") for role, _ in moves)
    assert ("CrimpingDiaphragm2", 5.0) in moves
    assert ("TranslationStage1", (3, -700)) in moves
    assert c._aperture_sweep_spec(("point1", "point3")) == ("CrimpingDiaphragm2", 5., 15.)


def test_screen_two_is_intercepted_before_clearing_screen_one():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {"Shutter1": "s1", "Shutter2": "s2"}
    c.controller_rules = {"point1": {"Shutter1": 1, "Shutter2": -1}}
    c._raise_if_cancelled = lambda: None
    events = []

    class Flipper:
        commanded_flipper_state = "UNKNOWN"

        def __init__(self, name):
            self.name = name

        def move_axis_abs(self, target):
            events.append((self.name, target))
            self.commanded_flipper_state = "UP_BLOCKED" if target == -1 else "DOWN_CLEAR"
            return 0

    devices = {role: Flipper(role) for role in c.ds_dict}
    c._device_for_role = devices.__getitem__
    c._command_route_flippers("point1")
    assert events == [("Shutter2", -1), ("Shutter1", 1)]


@pytest.mark.parametrize("target", [0, -1, 101, float("nan"), float("inf"), True])
def test_invalid_dm_search_opening_is_rejected_before_start(target):
    with pytest.raises(ValueError):
        DS_LaserPointing._normalise_search_config({"source_aperture_target_pct": target})


def test_worker_prepares_axes_then_sets_dm_once_and_routes_s1_before_starting_camera():
    c, events, axes = prepared_controller()
    c.pid_groups = {"group1": ("point1", "point3")}
    c.ds_dict = {"Camera": "camera", "MainLaserDiaphragm1": "dm", "Shutter1": "s1",
                 "CrimpingDiaphragm1": "d1", "CrimpingDiaphragm2": "d2"}
    c.controller_rules = {
        "point1": {"MainLaserDiaphragm1": 100, "Shutter1": -1, "CrimpingDiaphragm1": 10, "CrimpingDiaphragm2": 100},
        "point3": {"MainLaserDiaphragm1": 100, "Shutter1": -1, "CrimpingDiaphragm1": 5, "CrimpingDiaphragm2": 100},
    }
    dm = SimpleNamespace(position=70.)
    flipper = SimpleNamespace(commanded_flipper_state="DOWN_CLEAR")

    def raise_flipper(value):
        events.append(("S1", value))
        flipper.commanded_flipper_state = "UP_BLOCKED"
        return 0

    flipper.move_axis_abs = raise_flipper
    camera = SimpleNamespace(isgrabbing=False, start_grabbing=lambda: events.append(("camera", "start")))
    devices = {**axes, "MainLaserDiaphragm1": dm, "Shutter1": flipper,
               "CrimpingDiaphragm1": SimpleNamespace(position=100), "CrimpingDiaphragm2": SimpleNamespace(position=100)}
    c.devices = {"camera": camera}
    c._device_for_role = devices.__getitem__
    c._active_point = ""
    c._search_stop = Event()
    c._search_pause = Event()
    c._search_history = []
    c._search_session_id = "offline-startup"
    c._search_progress = {}
    c._search_initial_state = {}
    c.cgc = True
    c._restore_on_cancel = True
    c._record_alignment_event = lambda *_args, **_kwargs: None
    c.error = lambda message: pytest.fail(message)

    def capture():
        events.append(("capture", "state"))
        return {"actuators": {}, "optics": {"DM": {"position": dm.position}}}

    def move(device, target, _config):
        events.append(("DM" if device is dm else "aperture", target))
        device.position = target

    c._capture_alignment_state = capture
    c._move_single_axis = move
    c._point_stages = lambda _: [("sensitive", [("group1", ("point1", "point3"))])]
    c._optimise_group = lambda *_: events.append(("search", "group1")) or {}
    c._measure_aperture_cycle = lambda *_: None
    c._read_beam_shape = lambda: {"roundness_error_pct": 1}
    c._store_pending_reference = lambda _: None
    c._accept_pending_alignment_reference = lambda _: 1
    cfg = c._normalise_search_config({"source_aperture_target_pct": 9.2})
    c._automatic_search_worker(cfg)
    assert c._search_status == "finished"
    assert events.index(("prepare", "ActuatorY1")) < events.index(("capture", "state"))
    assert events.index(("DM", 9.2)) < events.index(("S1", -1)) < events.index(("camera", "start"))
    assert events.index(("camera", "start")) < events.index(("search", "group1"))
    assert [event for event in events if event[0] == "DM"] == [("DM", 9.2)]
    assert all(("prepare", role) not in events for role in ("ActuatorX2", "ActuatorY2"))
