import json
from enum import Enum
from math import hypot
from threading import Barrier, Event, Lock, Thread
from types import SimpleNamespace

import pytest
from DeviceServers.control.laser_pointing.automatic_search import (
    SearchParameters,
    bounded_pattern_search,
    optical_point_group,
)
from DeviceServers.control.laser_pointing.DS_LaserPointing import (
    AxisStopUnconfirmed,
    DS_LaserPointing,
    LaserNotVisible,
    SearchCancelled,
)


@pytest.mark.parametrize(
    ("point_name", "expected_group"),
    [
        ("point1", 1),
        ("POINT3", 1),
        ("point4", 2),
        ("point6", 2),
        ("working", 0),
        ("point7", 0),
        ("", 0),
    ],
)
def test_optical_point_group_enforces_diaphragm_mount_pair(point_name, expected_group):
    assert optical_point_group(point_name) == expected_group


def test_manual_moves_use_their_own_session_and_restore_idle_mode():
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_stop = Event()
    controller._search_stop.set()
    controller._search_thread = controller._point_application_thread = None
    controller._search_session_id = "previous-auto-session"
    controller._alignment_pending_reference = {}
    controller._search_config = {}
    controller._active_point = "point3"
    controller._actuator_group_entry = lambda _: ("near", ("X", "Y"))
    controller._actuator_lifecycle = lambda _: {"ready": True}
    controller._device_for_role = lambda role: role
    controller._persist_alignment_properties = lambda _: None
    controller._push_alignment_value = lambda *_: None

    def move(device, target, _config):
        assert device == "X" and target == 4.0
        assert controller.alignment_mode() == "manual"
        assert not controller._search_stop.is_set()

    controller._move_single_axis = move
    assert controller.alignment_mode() == "idle"
    assert controller.move_active_actuator('{"role":"X","target":4}') == 0
    event = json.loads(controller._alignment_event_json)
    assert event["source"] == "manual"
    assert event["session_id"] != controller._search_session_id
    assert event["point"] == "point3"
    assert controller.alignment_mode() == "idle"

    controller._alignment_pending_reference = {"session_id": "previous-auto-session"}
    assert controller.alignment_mode() == "automatic"


class _InitializableAxis:
    def __init__(self, name, events, succeeds=True):
        self.name = name
        self.events = events
        self.succeeds = succeeds
        self.hardware_connection_state = "CONNECTED"
        self.initialization_state = "NOT_REQUESTED"
        self.hardware_lifecycle_status = "passively discovered"
        self.state = "STANDBY"

    def turn_on(self):
        self.events.append(self.name)
        if not self.succeeds:
            self.hardware_connection_state = "DISCONNECTED"
            self.initialization_state = "FAILED"
            self.hardware_lifecycle_status = "USB unavailable"
            self.state = "FAULT"
            return
        self.hardware_connection_state = "READY"
        self.initialization_state = "SUCCEEDED"
        self.hardware_lifecycle_status = "axis ready"
        self.state = "ON"


def _pair_initialization_controller(point="point3", second_succeeds=True):
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_thread = None
    controller._active_point = point
    controller._actuator_initialization_status = {}
    events = []
    axes = {
        "ActuatorX1": _InitializableAxis("ActuatorX1", events),
        "ActuatorY1": _InitializableAxis(
            "ActuatorY1", events, succeeds=second_succeeds
        ),
    }
    controller._actuator_group_entry = lambda group: (
        "Actuators 1", ("ActuatorX1", "ActuatorY1")
    )
    controller._device_for_role = axes.__getitem__
    return controller, events


def test_active_pair_initialization_is_sequential_and_point_interlocked():
    controller, events = _pair_initialization_controller()

    assert DS_LaserPointing.initialize_active_pair(controller) == 0
    assert events == ["ActuatorX1", "ActuatorY1"]
    assert controller._actuator_initialization_status["phase"] == "complete"

    controller._active_point = ""
    with pytest.raises(RuntimeError, match="select optical point"):
        DS_LaserPointing.initialize_active_pair(controller)


def test_active_pair_initialization_stops_after_first_axis_failure():
    controller, events = _pair_initialization_controller(second_succeeds=False)

    with pytest.raises(RuntimeError, match="ActuatorY1 did not initialise"):
        DS_LaserPointing.initialize_active_pair(controller)

    assert events == ["ActuatorX1", "ActuatorY1"]
    assert controller._actuator_initialization_status["phase"] == "failed"
    assert controller._actuator_initialization_status["completed"] == ["ActuatorX1"]


def test_point_application_returns_immediately_and_locks_mounts_until_readback():
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_stop = Event()
    controller._search_thread = None
    controller._point_application_thread = None
    controller._active_point = "point3"
    controller._actuator_initialization_status = {}
    controller._search_progress = {}
    controller._search_config = {}
    controller.controller_rules = {"point1": {"Optic": 1.0}}
    entered = Event()
    release = Event()

    def apply_point(point_name, _config):
        entered.set()
        release.wait(1)
        controller._active_point = point_name

    controller._apply_point = apply_point

    assert DS_LaserPointing.apply_controller_point(controller, "point1") == 0
    assert entered.wait(1)
    assert controller._active_point == ""
    assert controller._search_progress["phase"] == "manual_point"
    assert controller._actuator_initialization_status["group"] == 0

    release.set()
    controller._point_application_thread.join(1)
    assert controller._active_point == "point1"
    assert controller._search_progress["phase"] == "manual_point_complete"


def test_point_preset_devices_are_applied_sequentially():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point1": {"First": 1.0, "Second": 2.0, "Third": 3.0}
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    events = []
    controller._move_single_axis = (
        lambda device, target, _config: events.append((device, target))
    )

    DS_LaserPointing._apply_point(controller, "point1", {})

    assert events == [("First", 1.0), ("Second", 2.0), ("Third", 3.0)]
    assert controller._active_point == "point1"


def test_numbered_point_excludes_flipper_and_moves_dl():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point1": {
            "Shutter1": -1.0,
            "HalfWavePlate1": 20.5,
            "TranslationStage1": (3, -700.0),
            "CrimpingDiaphragm1": 40.0,
            "CrimpingDiaphragm2": 60.0,
        }
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    events = []

    def move(device, target, _config):
        events.append((device, target))
        if device == "Shutter1":
            pytest.fail("flippers must not be part of point application")

    controller._move_single_axis = move
    controller._move_multi_axis = (
        lambda device, target, _config: events.append((device, target))
    )

    DS_LaserPointing._apply_point(controller, "point1", {})

    assert events == [
        ("CrimpingDiaphragm1", 40.0),
        ("CrimpingDiaphragm2", 60.0),
        ("TranslationStage1", (3, -700.0)),
        ("HalfWavePlate1", 20.5),
    ]
    assert controller._active_point == "point1"


@pytest.mark.parametrize('manual', [False, True])
def test_numbered_point_attempts_all_diaphragms_before_reporting_failure(manual):
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point3": {
            "CrimpingDiaphragm1": 10.0,
            "CrimpingDiaphragm2": 60.0,
        }
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    controller._ensure_point_optics_ready = lambda *_: None
    controller.warn = lambda *_: None
    events = []

    def move(device, target, _config):
        events.append((device, target))
        if device == "CrimpingDiaphragm1":
            raise RuntimeError("jammed")

    controller._move_single_axis = move

    if manual:
        controller._point_application_worker('point3', {})
        assert controller._active_point == 'point3'
        assert controller._actuator_initialization_status['group'] == 1
        assert controller._search_progress['aperture_warnings'] == ['CrimpingDiaphragm1: jammed']
    else:
        with pytest.raises(RuntimeError, match="after attempting all diaphragms"):
            DS_LaserPointing._apply_point(controller, "point3", {})
        assert controller._active_point == ''

    assert events == [
        ("CrimpingDiaphragm1", 10.0),
        ("CrimpingDiaphragm2", 60.0),
    ]


def test_working_point_moves_waveplate_and_all_diaphragms_concurrently():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "MainLaserDiaphragm1": "main",
        "CrimpingDiaphragm1": "iris-1",
        "CrimpingDiaphragm2": "iris-2",
        "HalfWavePlate1": "wave-plate",
    }
    controller.controller_rules = {
        "working": {
            "MainLaserDiaphragm1": 75.0,
            "CrimpingDiaphragm1": 90.0,
            "HalfWavePlate1": 20.5,
        }
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    events = []
    moving = Barrier(4)

    def move(device, target, _config):
        moving.wait(timeout=2)
        events.append((device, target))

    controller._move_single_axis = move

    DS_LaserPointing._apply_point(controller, "working", {})

    assert set(events) == {
        ("HalfWavePlate1", 20.5),
        ("MainLaserDiaphragm1", 100.0),
        ("CrimpingDiaphragm1", 100.0),
        ("CrimpingDiaphragm2", 100.0),
    }
    assert controller._active_point == "working"


def test_effective_working_rule_exposes_open_diaphragms_and_down_shutters():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "MainLaserDiaphragm1": "main",
        "CrimpingDiaphragm1": "iris",
        "HalfWavePlate1": "wave-plate",
        "Shutter1": "shutter-1",
        "Shutter2": "shutter-2",
    }
    controller.controller_rules = {
        "working": {
            "MainLaserDiaphragm1": 75.0,
            "HalfWavePlate1": 20.5,
            "Shutter1": -1.0,
        }
    }

    DS_LaserPointing._normalise_working_rule(controller)

    assert controller.controller_rules["working"] == {
        "MainLaserDiaphragm1": 100.0,
        "CrimpingDiaphragm1": 100.0,
        "HalfWavePlate1": 20.5,
        "Shutter1": 1.0,
        "Shutter2": 1.0,
    }


def test_working_point_attempts_all_diaphragms_when_one_fails():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "CrimpingDiaphragm1": "iris-1",
        "CrimpingDiaphragm2": "iris-2",
    }
    controller.controller_rules = {
        "working": {
            "CrimpingDiaphragm1": 100.0,
            "CrimpingDiaphragm2": 100.0,
        }
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    events = []

    def move(device, target, _config):
        events.append((device, target))
        if device == "CrimpingDiaphragm1":
            raise RuntimeError("jammed")

    controller._move_single_axis = move

    with pytest.raises(RuntimeError, match="CrimpingDiaphragm1: jammed"):
        DS_LaserPointing._apply_point(controller, "working", {})

    assert set(events) == {
        ("CrimpingDiaphragm1", 100.0),
        ("CrimpingDiaphragm2", 100.0),
    }
    assert controller._active_point == ""


def test_working_point_refuses_to_lower_shutters_without_waveplate_target():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "HalfWavePlate1": "wave-plate",
        "CrimpingDiaphragm1": "iris",
        "Shutter1": "shutter-1",
    }
    controller.controller_rules = {
        "working": {"CrimpingDiaphragm1": 100.0, "Shutter1": 1.0}
    }
    controller._active_point = "point3"
    controller._raise_if_cancelled = lambda: None
    moves = []
    controller._move_single_axis = (
        lambda device, target, _config: moves.append((device, target))
    )

    with pytest.raises(RuntimeError, match="no registered working target"):
        DS_LaserPointing._apply_point(controller, "working", {})

    assert moves == []
    assert controller._active_point == "point3"


def test_working_point_lowers_every_configured_shutter_even_with_stale_rule():
    class Flipper:
        def __init__(self):
            self.commanded_flipper_state = "UNKNOWN"
            self.commands = []

        def move_axis_abs(self, target):
            self.commands.append(target)
            self.commanded_flipper_state = (
                "UP_BLOCKED" if target == -1.0 else "DOWN_CLEAR"
            )

    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "Shutter1": "shutter-1",
        "Shutter2": "shutter-2",
    }
    controller.controller_rules = {"working": {"Shutter1": -1.0}}
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    flippers = {"Shutter1": Flipper(), "Shutter2": Flipper()}
    controller._device_for_role = flippers.__getitem__

    controller._move_single_axis = lambda *_args: None

    DS_LaserPointing._apply_point(controller, "working", {})

    assert flippers["Shutter1"].commands == [1.0]
    assert flippers["Shutter2"].commands == [1.0]
    assert flippers["Shutter1"].commanded_flipper_state == "DOWN_CLEAR"
    assert flippers["Shutter2"].commanded_flipper_state == "DOWN_CLEAR"
    assert controller._active_point == "working"


@pytest.mark.parametrize(
    "camera_number, route",
    [
        (1, {"Shutter1": -1.0, "Shutter2": 1.0}),
        (2, {"Shutter1": 1.0, "Shutter2": -1.0}),
    ],
)
def test_numbered_points_preserve_route_and_working_lowers_all_shutters(
    camera_number, route
):
    class Flipper:
        def __init__(self):
            self.commanded_flipper_state = "UNKNOWN"
            self.position = 0.0  # The physical device always reports zero.
            self.commands = []

        def move_axis_abs(self, target):
            self.commands.append(target)
            self.commanded_flipper_state = (
                "UP_BLOCKED" if target == -1.0 else "DOWN_CLEAR"
            )

    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "Camera": f"manip/V0/Cam{camera_number}_V0",
        "Shutter1": "shutter-1",
        "Shutter2": "shutter-2",
    }
    controller.controller_rules = {
        **{f"point{number}": dict(route) for number in range(1, 7)},
        "working": dict(route),
    }
    flippers = {"Shutter1": Flipper(), "Shutter2": Flipper()}
    controller._device_for_role = flippers.__getitem__
    controller._raise_if_cancelled = lambda: None
    controller._active_point = ""
    controller._actuator_initialization_status = {}

    for number in range(1, 7):
        DS_LaserPointing._apply_point(controller, f"point{number}", {})
    DS_LaserPointing._apply_point(controller, "working", {})

    for role, flipper in flippers.items():
        expected = []
        if role in route:
            expected.append(route[role])
        if not expected or expected[-1] != 1.0:
            expected.append(1.0)
        assert flipper.commands == expected
        assert flipper.position == 0.0
        assert flipper.commanded_flipper_state == "DOWN_CLEAR"


def test_cam2_confirms_all_working_optics_before_lowering_shutters():
    events = []

    class Flipper:
        def __init__(self, role):
            self.role = role
            self.commanded_flipper_state = "UNKNOWN"

        def move_axis_abs(self, target):
            events.append((self.role, target))
            self.commanded_flipper_state = (
                "UP_BLOCKED" if target == -1.0 else "DOWN_CLEAR"
            )

    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "Camera": "manip/V0/Cam2_V0",
        "MainLaserDiaphragm1": "main-1",
        "MainLaserDiaphragm2": "main-2",
        "CrimpingDiaphragm1": "iris-1",
        "CrimpingDiaphragm2": "iris-2",
        "HalfWavePlate1": "wave-plate",
        "TranslationStage1": ("dl", [3]),
        "Shutter1": "shutter-1",
        "Shutter2": "shutter-2",
    }
    controller.controller_rules = {
        "working": {
            "Shutter1": 1.0,
            "Shutter2": -1.0,
            "MainLaserDiaphragm1": 100.0,
            "MainLaserDiaphragm2": 100.0,
            "CrimpingDiaphragm1": 100.0,
            "CrimpingDiaphragm2": 100.0,
            "HalfWavePlate1": 20.5,
            "TranslationStage1": (3, 0.0),
        }
    }
    flippers = {role: Flipper(role) for role in ("Shutter1", "Shutter2")}
    controller._device_for_role = lambda role: flippers.get(role, role)
    both_axis_types_moving = Barrier(6)

    def move(device, target, _config):
        both_axis_types_moving.wait(timeout=2)
        events.append((device, target))

    controller._move_single_axis = controller._move_multi_axis = move
    controller._raise_if_cancelled = lambda: None
    controller._active_point = "point6"
    controller._actuator_initialization_status = {}

    DS_LaserPointing._apply_point(controller, "working", {})

    assert set(events[:-2]) == {
        ("HalfWavePlate1", 20.5),
        ("MainLaserDiaphragm1", 100.0),
        ("MainLaserDiaphragm2", 100.0),
        ("CrimpingDiaphragm1", 100.0),
        ("CrimpingDiaphragm2", 100.0),
        ("TranslationStage1", (3, 0.0)),
    }
    assert events[-2:] == [("Shutter1", 1.0), ("Shutter2", 1.0)]
    assert controller._active_point == "working"


def test_cam2_working_does_not_lower_either_flipper_if_optics_fail():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "Camera": "manip/V0/Cam2_V0",
        "CrimpingDiaphragm1": "iris-1",
        "Shutter1": "shutter-1",
        "Shutter2": "shutter-2",
    }
    controller.controller_rules = {"working": {"CrimpingDiaphragm1": 100.0}}
    controller._device_for_role = lambda role: role
    controller._move_single_axis = (
        lambda _device, _target, _config: (_ for _ in ()).throw(
            RuntimeError("diaphragm jammed")
        )
    )
    controller._raise_if_cancelled = lambda: None
    controller._active_point = "point6"

    with pytest.raises(RuntimeError, match="diaphragm jammed"):
        DS_LaserPointing._apply_point(controller, "working", {})
    assert controller._active_point == "point6"


def test_numbered_point_not_published_if_flipper_command_did_not_complete():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {
        "Camera": "manip/V0/Cam1_V0", "Shutter1": "shutter-1", "Shutter2": "shutter-2"
    }
    controller.controller_rules = {"point3": {"Shutter1": -1.0, "Shutter2": 1.0}}
    controller._raise_if_cancelled = lambda: None
    controller._active_point = "working"
    controller._device_for_role = lambda _role: SimpleNamespace(
        commanded_flipper_state="UNKNOWN", move_axis_abs=lambda _target: None
    )

    with pytest.raises(RuntimeError, match="commanded state is UNKNOWN"):
        DS_LaserPointing._apply_point(controller, "point3", {})
    assert controller._active_point == "working"


def test_multi_axis_point_move_uses_owis_array_command():
    class Owis:
        def __init__(self):
            self.commands = []
            self.position = -700.0

        def move_axis(self, command):
            self.commands.append(command)
            return "0"

        @staticmethod
        def get_status_axis(_axis):
            return 0

        def read_position_axis(self, _axis):
            return self.position

    controller = object.__new__(DS_LaserPointing)
    controller._raise_if_cancelled = lambda: None
    controller._interruptible_sleep = lambda _delay: None
    owis = Owis()

    DS_LaserPointing._move_multi_axis(
        controller,
        owis,
        (3, -700.0),
        {
            "motion_timeout_s": 1.0,
            "motion_poll_s": 0.01,
            "position_tolerance": 0.05,
            "position_stable_reads": 1,
        },
    )

    assert owis.commands == [[3.0, -700.0]]


def test_multi_axis_point_move_retries_transient_owis_read_timeout():
    class Owis:
        def __init__(self):
            self.status_calls = 0

        @staticmethod
        def move_axis(_command):
            return 0

        def get_status_axis(self, _axis):
            self.status_calls += 1
            if self.status_calls == 1:
                raise RuntimeError("API_DeviceTimedOut")
            return 0

        @staticmethod
        def read_position_axis(_axis):
            return 0.0

    controller = object.__new__(DS_LaserPointing)
    controller._raise_if_cancelled = lambda: None
    controller._interruptible_sleep = lambda _delay: None
    owis = Owis()

    DS_LaserPointing._move_multi_axis(
        controller,
        owis,
        (3, 0.0),
        {
            "motion_timeout_s": 1.0,
            "motion_poll_s": 0.01,
            "position_tolerance": 0.05,
            "position_stable_reads": 1,
        },
    )

    assert owis.status_calls == 2


@pytest.mark.parametrize("stop_failure", [False, True])
def test_cancel_point_stops_and_verifies_owis_before_releasing_lock(stop_failure):
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_stop, controller._search_pause = Event(), Event()
    controller._search_thread = controller._point_application_thread = None
    controller._search_status = "idle"
    controller._search_progress = {}
    controller._alignment_pending_reference = {}
    controller._active_point = "point5"
    controller.controller_rules = {
        "point3": {"TranslationStage1": [3, 0.0], "HalfWavePlate1": 20.5},
    }
    controller._search_config = DS_LaserPointing._normalise_search_config({})
    controller._ensure_point_optics_ready = lambda *_: None
    controller._record_alignment_event = lambda *_args, **_details: None
    controller.error = lambda *_: None
    controller._move_single_axis = lambda *_: pytest.fail("Optics moved after cancel")

    class Owis:
        def __init__(self):
            self.entered, self.stopping, self.release = Event(), Event(), Event()
            self.events = []
            self.fail = stop_failure

        def move_axis(self, args):
            self.events.append(("move", args))
            self.entered.set()
            return "0"

        def stop_axis(self, axis):
            self.events.append(("stop", axis))
            self.stopping.set()
            assert self.release.wait(2)
            return "controller rejected stop" if self.fail else "0"

        def get_status_axis(self, _axis):
            return 0  # ON even while moving.

        def read_position_axis(self, axis):
            self.events.append(("read", axis))
            return -300.0

    owis = Owis()
    controller._device_for_role = lambda _role: owis
    assert controller.apply_controller_point("point3") == 0
    try:
        assert owis.entered.wait(1)
        assert controller.cancel_automatic_search() == 0
        assert owis.stopping.wait(1)
        with pytest.raises(RuntimeError):
            controller.apply_controller_point("point3")
    finally:
        owis.release.set()
        controller._point_application_thread.join(3)
    assert not controller._point_application_is_running()
    assert controller._active_point == ""
    assert owis.events[0] == ("move", [3.0, 0.0])
    assert owis.events.count(("stop", 3)) == 1

    if stop_failure:
        assert controller._search_progress["phase"] == "axis_stop_unconfirmed"
        with pytest.raises(AxisStopUnconfirmed):
            controller.apply_controller_point("point3")
        owis.fail = False
        assert controller.cancel_automatic_search() == 0
        controller._point_application_thread.join(3)
        assert controller._search_progress["phase"] == "cancelled_keep_current"
        assert owis.events.count(("stop", 3)) == 2
    else:
        assert controller._search_progress["phase"] == "manual_point_cancelled"
    assert owis.events[-3:] == [("read", 3)] * 3
    assert controller._unconfirmed_axis_stop is None


def test_camera_verified_static_shutter_is_left_untouched_when_laser_is_visible():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point1": {"Shutter1": -1.0, "Diaphragm1": 40.0}
    }
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller.info = lambda _message: None
    events = []
    controller._device_for_role = lambda role: role
    controller._move_single_axis = (
        lambda device, target, _config: events.append((device, target))
    )

    DS_LaserPointing._apply_point(
        controller,
        "point1",
        {
            "camera_verified_roles": ["Shutter1"],
            "_camera_verified_roles_validated": True,
        },
    )

    assert events == [("Diaphragm1", 40.0)]
    assert controller._active_point == "point1"


def test_manual_point_application_excludes_flipper_without_special_config():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {"point1": {"Shutter1": -1.0}}
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None
    controller.info = lambda _message: None
    events = []
    controller._device_for_role = lambda role: role
    controller._move_single_axis = (
        lambda device, target, _config: events.append((device, target))
    )

    DS_LaserPointing._apply_point(
        controller,
        "point1",
        {"camera_verified_roles": ["Shutter1"]},
    )

    assert events == []


def test_first_pair_staged_run_uses_points_1_2_and_3_only():
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {
        "group1": ("point1", "point3"),
        "group2": ("point4", "point6"),
    }
    controller.controller_rules = {
        f"point{number}": {} for number in range(1, 7)
    }
    config = dict(DS_LaserPointing._normalise_search_config({
        "mode": "staged",
        "groups": ["group1"],
    }))

    assert DS_LaserPointing._point_stages(controller, config) == [
        ("medium", [("group1", ("point1", "point2"))]),
        ("sensitive", [("group1", ("point1", "point3"))]),
    ]


def test_camera_verified_role_must_be_static_across_the_run():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Shutter1": "manip/V0/s1"}
    controller.controller_rules = {
        "point1": {"Shutter1": -1.0},
        "point2": {"Shutter1": 1.0},
    }
    config = {"camera_verified_roles": ["Shutter1"], "restore_point": ""}
    stages = [("medium", [("group1", ("point1", "point2"))])]

    with pytest.raises(ValueError, match="changes target"):
        DS_LaserPointing._validate_camera_verified_roles(
            controller, config, stages
        )


def test_failed_optical_probe_restores_last_visible_mount_position(monkeypatch):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"group1": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._search_history = []
    controller._search_started_at = None
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = {
        "ActuatorX1": "x",
        "ActuatorY1": "y",
    }.__getitem__
    controller._fresh_position_and_state = lambda device: (
        5.0 if device == "x" else 7.0,
        "ON",
    )
    controller._search_bounds = lambda _devices, _start, _radius: (
        (-30.0, 30.0),
        (-30.0, 30.0),
    )
    moves = []
    current_position = [5.0, 7.0]

    def move_pair(_devices, position, _config):
        current_position[:] = position
        moves.append(tuple(position))

    controller._move_pair = move_pair

    def measure(point_name, _config):
        if tuple(current_position) == (6.0, 7.0):
            raise RuntimeError("laser left the visible path")
        return (10.0, 10.0) if point_name == "point1" else (8.0, 10.0)

    controller._measure_point = measure
    controller._read_beam_shape = lambda: {
        "roundness_pct": 98.0,
        "roundness_error_pct": 2.0,
    }

    def failed_pattern_search(objective, **_kwargs):
        assert objective((5.0, 7.0)) == 2.0
        objective((6.0, 7.0))

    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search",
        failed_pattern_search,
    )
    config = {
        "radius": 30.0,
        "tolerance_px": 2.0,
        "roundness_tolerance_pct": 7.0,
        "max_evaluations": 16,
        "minimum_improvement_px": 0.1,
        "probe_repetitions": 3,
        "unchanged_response_tolerance_px": 0.25,
    }

    with pytest.raises(RuntimeError, match="laser left the visible path"):
        DS_LaserPointing._optimise_group(
            controller,
            "group1",
            ("point1", "point3"),
            "sensitive",
            1,
            2.0,
            config,
            {},
        )

    assert moves == [(5.0, 7.0), (6.0, 7.0), (5.0, 7.0)]


def test_invisible_directional_probe_is_rejected_without_aborting_search(
    monkeypatch,
):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"group1": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._search_history = []
    controller._search_started_at = None
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = {
        "ActuatorX1": "x",
        "ActuatorY1": "y",
    }.__getitem__
    controller._fresh_position_and_state = lambda device: (
        5.0 if device == "x" else 7.0,
        "ON",
    )
    controller._search_bounds = lambda *_args: ((-30.0, 30.0), (-30.0, 30.0))
    controller._search_stage_bests = {}
    moves = []
    position = [5.0, 7.0]

    def move_pair(_devices, target, _config):
        position[:] = target
        moves.append(tuple(target))

    controller._move_pair = move_pair

    def measure(_point_name, _config):
        if tuple(position) == (6.0, 7.0):
            raise LaserNotVisible("beam left the camera")
        return (10.0, 10.0)

    controller._measure_point = measure
    controller._read_beam_shape = lambda: {
        "roundness_pct": 98.0,
        "roundness_error_pct": 2.0,
        "contour_centre_drift_px": 0.0,
    }

    def search(objective, **_kwargs):
        assert objective((5.0, 7.0)) == 2.0
        assert objective((6.0, 7.0)) == 100.0
        assert tuple(position) == (5.0, 7.0)
        return SimpleNamespace(
            best_position=(5.0, 7.0),
            best_score=2.0,
            evaluations=2,
            reason="minimum_step",
        )

    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search",
        search,
    )
    config = {
        "radius": 30.0,
        "roundness_tolerance_pct": 7.0,
        "max_evaluations": 16,
        "minimum_improvement_px": 0.1,
        "probe_repetitions": 3,
        "unchanged_response_tolerance_px": 0.25,
    }

    result = DS_LaserPointing._optimise_group(
        controller,
        "group1",
        ("point1", "point3"),
        "sensitive",
        1,
        2.0,
        config,
        {},
    )

    assert result["best_position"] == [5.0, 7.0]
    assert controller._search_history[-1]["roundness_error_pct"] == 100.0
    assert controller._search_history[-1]["message"].startswith(
        "Beam disappeared; rejecting probe"
    )


def test_worse_probe_returns_to_last_good_actuator_position(monkeypatch):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"near": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._search_history = []
    controller._search_started_at = None
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = {
        "ActuatorX1": "x", "ActuatorY1": "y"
    }.__getitem__
    controller._fresh_position_and_state = lambda _device: (0.0, "ON")
    controller._search_bounds = lambda *_args: ((-2, 2), (-2, 2))
    moves = []
    movement_messages = []
    position = [0.0, 0.0]

    def move(_devices, target, _config):
        position[:] = target
        moves.append(tuple(target))
        movement_messages.append(
            controller._search_progress.get("message", "")
        )

    controller._move_pair = move
    measured_points = []
    controller._measure_point = lambda point, _config: (
        measured_points.append(point) or (40.0, 40.0)
    )
    scores = {(0.0, 0.0): 10.0, (1.0, 0.0): 20.0, (0.0, 1.0): 5.0}
    controller._read_beam_shape = lambda: {
        "roundness_error_pct": scores[tuple(position)],
        "roundness_pct": 100.0 - scores[tuple(position)],
        "contour_centre_drift_px": 0.0,
    }

    def fake_search(objective, **_kwargs):
        assert objective((0.0, 0.0)) == 10.0
        assert objective((1.0, 0.0)) == 20.0
        assert tuple(position) == (0.0, 0.0)
        assert objective((0.0, 1.0)) == 5.0
        return SimpleNamespace(
            best_position=(0.0, 1.0), best_score=5.0,
            evaluations=3, reason="tolerance",
        )

    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search", fake_search,
    )
    config = {
        "radius": 2.0, "roundness_tolerance_pct": 7.0,
        "max_evaluations": 3, "minimum_improvement_px": 0.1,
        "probe_repetitions": 1, "unchanged_response_tolerance_px": 0.25,
    }

    result = DS_LaserPointing._optimise_group(
        controller, "near", ("point1", "point3"), "sensitive", 1,
        1.0, config, {},
    )

    assert result["best_position"] == [0.0, 1.0]
    assert measured_points == ["point3", "point3", "point3"]
    assert moves[:4] == [
        (0.0, 0.0), (1.0, 0.0), (0.0, 0.0), (0.0, 1.0)
    ]
    assert movement_messages[1] == (
        "Moving near: ActuatorX1 to 1.000 (+1.000), "
        "ActuatorY1 to 0.000 (+0.000)"
    )


def test_noisier_fine_pass_retains_better_position_from_coarse_pass(monkeypatch):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"near": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._search_history = []
    controller._search_started_at = None
    controller._search_stage_bests = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = {
        "ActuatorX1": "x", "ActuatorY1": "y"
    }.__getitem__
    position = [0.0, 0.0]
    controller._fresh_position_and_state = lambda device: (
        position[0] if device == "x" else position[1], "ON"
    )
    controller._search_bounds = lambda *_args: ((-3, 3), (-3, 3))
    moves = []

    def move(_devices, target, _config):
        position[:] = target
        moves.append(tuple(target))

    controller._move_pair = move
    results = iter([
        SimpleNamespace(
            best_position=(1.0, 0.0), best_score=5.0,
            evaluations=5, reason="minimum_step",
        ),
        SimpleNamespace(
            best_position=(2.0, 0.0), best_score=8.0,
            evaluations=5, reason="minimum_step",
        ),
    ])
    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search",
        lambda *_args, **_kwargs: next(results),
    )
    config = {
        "radius": 3.0, "roundness_tolerance_pct": 7.0,
        "max_evaluations": 5, "minimum_improvement_px": 0.1,
        "probe_repetitions": 1, "unchanged_response_tolerance_px": 0.25,
    }

    coarse = DS_LaserPointing._optimise_group(
        controller, "near", ("point1", "point3"), "sensitive", 1,
        2.0, config, {},
    )
    fine = DS_LaserPointing._optimise_group(
        controller, "near", ("point1", "point3"), "sensitive", 1,
        1.0, config, {},
    )

    assert coarse["best_position"] == [1.0, 0.0]
    assert fine["best_position"] == [1.0, 0.0]
    assert fine["best_roundness_error_pct"] == 5.0
    assert moves[-1] == (1.0, 0.0)


def test_cancelled_search_does_not_issue_a_rollback_move(monkeypatch):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"group1": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._search_history = []
    controller._search_started_at = None
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = {
        "ActuatorX1": "x",
        "ActuatorY1": "y",
    }.__getitem__
    controller._fresh_position_and_state = lambda device: (
        5.0 if device == "x" else 7.0,
        "ON",
    )
    controller._search_bounds = lambda _devices, _start, _radius: (
        (-30.0, 30.0),
        (-30.0, 30.0),
    )
    moves = []
    controller._move_pair = (
        lambda _devices, position, _config: moves.append(tuple(position))
    )

    def cancelled_pattern_search(*_args, **_kwargs):
        raise SearchCancelled()

    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search",
        cancelled_pattern_search,
    )
    config = {
        "radius": 30.0,
        "tolerance_px": 2.0,
        "roundness_tolerance_pct": 7.0,
        "max_evaluations": 16,
        "minimum_improvement_px": 0.1,
        "probe_repetitions": 3,
        "unchanged_response_tolerance_px": 0.25,
    }

    with pytest.raises(SearchCancelled):
        DS_LaserPointing._optimise_group(
            controller,
            "group1",
            ("point1", "point3"),
            "sensitive",
            1,
            2.0,
            config,
            {},
        )

    assert moves == []


def test_plain_cancel_keeps_current_position_without_another_move(monkeypatch):
    controller = object.__new__(DS_LaserPointing)
    controller.pid_groups = {"group1": ("point1", "point3")}
    controller.groups = {"Actuators 1": ("ActuatorX1", "ActuatorY1")}
    controller._search_stop = Event()
    controller._restore_on_cancel = False
    controller._search_history = []
    controller._search_progress = {}
    controller._search_started_at = None
    controller._raise_if_cancelled = lambda: None
    controller._adaptive_search_model = {}
    controller._device_for_role = {
        "ActuatorX1": "x", "ActuatorY1": "y"
    }.__getitem__
    position = [0.0, 0.0]
    controller._fresh_position_and_state = lambda device: (
        position[0] if device == "x" else position[1], "ON"
    )
    controller._search_bounds = lambda *_args: ((-10, 10), (-10, 10))
    moves = []

    def move(_devices, target, _config):
        position[:] = target
        moves.append(tuple(target))

    controller._move_pair = move
    controller._measure_point = lambda _point, _config: (40.0, 40.0)
    controller._read_beam_shape = lambda: {
        "roundness_error_pct": 5.0,
        "roundness_pct": 95.0,
        "contour_centre_drift_px": 0.0,
    }

    def interrupted_search(objective, **_kwargs):
        assert objective((0.0, 0.0)) == 5.0
        # Represent a cancellation received after a command began but before
        # the new position obtained a valid camera measurement.
        position[:] = (4.0, -3.0)
        controller._search_stop.set()
        raise SearchCancelled()

    monkeypatch.setitem(
        DS_LaserPointing._optimise_group.__globals__,
        "bounded_pattern_search",
        interrupted_search,
    )
    config = DS_LaserPointing._normalise_search_config({
        "step_schedule": [2.0],
    })

    with pytest.raises(SearchCancelled):
        DS_LaserPointing._optimise_group(
            controller,
            "group1",
            ("point1", "point3"),
            "sensitive",
            1,
            2.0,
            config,
            {},
        )

    assert position == [4.0, -3.0]
    assert moves[-1] == (0.0, 0.0)
    assert controller._search_stop.is_set()


def test_parallel_pair_move_preserves_cancellation_signal():
    controller = object.__new__(DS_LaserPointing)
    controller._move_single_axis = lambda *_args: (_ for _ in ()).throw(
        SearchCancelled()
    )

    with pytest.raises(SearchCancelled):
        DS_LaserPointing._move_pair(
            controller, ("x", "y"), (1.0, 2.0), {}
        )


def test_measurement_retries_a_transient_invalid_camera_frame():
    import numpy as np

    class Camera:
        def __init__(self):
            self.frame_reads = 0
            self.isgrabbing = True
            self.width = 81
            self.height = 81
            self.center_gravity_threshold = 10

        @property
        def image(self):
            self.frame_reads += 1
            if self.frame_reads == 1:
                return None
            yy, xx = np.indices((81, 81), dtype=float)
            return 220 * np.exp(-0.5 * (((xx - 34) / 7) ** 2
                                           + ((yy - 42) / 7) ** 2))

    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "camera"}
    controller.devices = {"camera": Camera()}
    controller._apply_point = lambda _point, _config: None
    controller._raise_if_cancelled = lambda: None
    waits = []
    controller._interruptible_sleep = waits.append
    config = {
        "samples": 1,
        "invalid_frame_retries": 1,
        "camera_frame_wait_s": 0.25,
        "sample_interval_s": 0.2,
    }

    assert DS_LaserPointing._measure_point(
        controller, "point6", config
    ) == pytest.approx((34.0, 42.0), abs=0.25)
    assert controller._read_beam_shape()["contour_count"] >= 3
    assert waits == [0.25, 0.25]


def test_aperture_cycle_sweeps_repeats_and_finishes_closed():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point1": {"CrimpingDiaphragm1": 10.0},
        "point3": {"CrimpingDiaphragm1": 5.0},
    }
    controller._active_point = "point3"
    controller._search_stop = Event()
    controller._search_progress = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    aperture_position = [5.0]
    moves = []

    def move(_device, target, _config):
        aperture_position[0] = float(target)
        moves.append(float(target))

    def measure(_point, _config):
        displacement = 0.2 * (aperture_position[0] - 5.0)
        return 40.0 + displacement, 40.0

    def shape():
        return {
            "roundness_error_pct": 4.0,
            "roundness_pct": 96.0,
            "shape_centroid": [40.0, 40.0],
            "sigma_major_px": 10.0,
        }

    controller._move_single_axis = move
    controller._measure_point = measure
    controller._read_beam_shape = shape
    config = DS_LaserPointing._normalise_search_config({
        "aperture_sweep_positions": 3,
        "aperture_cycle_count": 2,
        "aperture_samples": 1,
    })

    centroid = DS_LaserPointing._measure_aperture_cycle(
        controller, ("point1", "point3"), config
    )

    assert moves == [7.5, 10.0, 5.0, 10.0, 5.0, 10.0, 5.0]
    assert aperture_position == [5.0]
    assert centroid[0] == pytest.approx(40.25)
    assert controller._last_beam_shape["aperture_measurement_count"] == 8
    assert controller._last_beam_shape["aperture_centre_drift_px"] > 0
    assert controller._last_beam_shape["roundness_error_pct"] > 4.0
    assert controller._search_progress["phase"] == "aperture_cycle_measured"


def test_failed_aperture_measurement_restores_closed_position():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "point4": {"CrimpingDiaphragm2": 15.0},
        "point6": {"CrimpingDiaphragm2": 5.0},
    }
    controller._active_point = "point6"
    controller._search_stop = Event()
    controller._search_progress = {}
    controller._raise_if_cancelled = lambda: None
    controller._device_for_role = lambda role: role
    aperture_position = [5.0]
    moves = []

    def move(_device, target, _config):
        aperture_position[0] = float(target)
        moves.append(float(target))

    def measure(_point, _config):
        if aperture_position[0] > 5.0:
            raise LaserNotVisible("beam disappeared")
        return 40.0, 40.0

    controller._move_single_axis = move
    controller._measure_point = measure
    controller._read_beam_shape = lambda: {
        "roundness_error_pct": 4.0,
        "roundness_pct": 96.0,
        "shape_centroid": [40.0, 40.0],
        "sigma_major_px": 10.0,
    }
    config = DS_LaserPointing._normalise_search_config({
        "aperture_sweep_positions": 3,
    })

    with pytest.raises(LaserNotVisible, match="beam disappeared"):
        DS_LaserPointing._measure_aperture_cycle(
            controller, ("point4", "point6"), config
        )

    assert moves == [10.0, 5.0]
    assert aperture_position == [5.0]
    assert controller._active_point == "point6"


def test_measurement_discards_a_beamless_pulsed_laser_frame():
    import numpy as np

    class Camera:
        def __init__(self):
            self.frame_reads = 0
            self.isgrabbing = True
            self.width = 81
            self.height = 81
            self.center_gravity_threshold = 10

        @property
        def image(self):
            self.frame_reads += 1
            if self.frame_reads == 1:
                return np.zeros((81, 81), dtype=float)
            yy, xx = np.indices((81, 81), dtype=float)
            return 220 * np.exp(
                -0.5 * (((xx - 34) / 7) ** 2 + ((yy - 42) / 7) ** 2)
            )

    camera = Camera()
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "camera"}
    controller.devices = {"camera": camera}
    controller._active_point = "point6"
    controller._raise_if_cancelled = lambda: None
    waits = []
    controller._interruptible_sleep = waits.append
    config = {
        "samples": 1,
        "invalid_frame_retries": 1,
        "camera_frame_wait_s": 0.25,
        "sample_interval_s": 0.2,
    }

    assert DS_LaserPointing._measure_point(
        controller, "point6", config
    ) == pytest.approx((34.0, 42.0), abs=0.25)
    assert camera.frame_reads == 2
    assert waits == [0.25, 0.25]


def test_camera_profile_settings_bypass_stale_taurus_cache():
    class Source(Enum):
        DEV = "direct"
        CACHE_DEV = "cached"

    class Proxy:
        def __init__(self):
            self.source = Source.CACHE_DEV
            self.sources = []

        def get_source(self):
            return self.source

        def set_source(self, source):
            self.source = source
            self.sources.append(source)

        def read_attribute(self, name):
            assert self.source is Source.DEV
            values = {
                "center_gravity_threshold": 50,
                "width": 400,
                "height": 400,
                "isgrabbing": True,
            }
            return SimpleNamespace(value=values[name])

    class Camera:
        center_gravity_threshold = 120
        width = 300
        height = 300
        isgrabbing = False

        def __init__(self):
            self.proxy = Proxy()

        def getDeviceProxy(self):
            return self.proxy

    camera = Camera()

    values = DS_LaserPointing._fresh_camera_values(
        camera,
        "center_gravity_threshold",
        "width",
        "height",
        "isgrabbing",
    )

    assert values == {
        "center_gravity_threshold": 50,
        "width": 400,
        "height": 400,
        "isgrabbing": True,
    }
    assert camera.proxy.sources == [Source.DEV, Source.CACHE_DEV]


def test_automatic_worker_revisits_both_points_before_declaring_convergence():
    controller = object.__new__(DS_LaserPointing)
    controller.devices = {"camera": type("Camera", (), {"isgrabbing": True})()}
    controller.ds_dict = {"Camera": "camera"}
    controller.pid_groups = {
        "near": ("point1", "point3"),
        "far": ("point4", "point6"),
    }
    controller._search_stop = Event()
    controller._search_pause = Event()
    controller._search_progress = {}
    controller._search_history = []
    controller._search_status = "running"
    controller._search_started_at = None
    controller._search_session_id = "session-1"
    controller._pause_active = False
    controller._active_point = "point3"
    controller._capture_alignment_state = lambda: {
        "active_point": controller._active_point,
        "actuators": {},
        "optics": {},
    }
    stored_candidates = []
    controller._store_pending_reference = stored_candidates.append
    accepted_metadata = []
    controller._accept_pending_alignment_reference = lambda metadata: (
        accepted_metadata.append(metadata) or 2
    )
    controller._record_alignment_event = lambda *_args, **_kwargs: None
    controller._raise_if_cancelled = lambda: None
    controller._validate_camera_verified_roles = lambda *_args: None
    controller._prepare_search_axes = lambda *_args: None
    controller._apply_point = lambda *_args: None
    controller._point_stages = lambda _config: [("sensitive", [
        ("near", ("point1", "point3")),
        ("far", ("point4", "point6")),
    ])]
    calls = []
    current_point = [None]
    pass_number = [0]

    def optimise(group, _pair, _stage, _cycle, step, _config, _origins):
        calls.append(("optimise", group, step))
        if group == "far":
            pass_number[0] += 1
        return {"best_roundness_error_pct": 1.0}

    def measure(point, _config):
        current_point[0] = point
        calls.append(("measure", point))
        return (20.0, 20.0)

    controller._optimise_group = optimise
    controller._measure_point = measure
    controller._read_beam_shape = lambda: {
        "roundness_error_pct": (
            9.0 if pass_number[0] == 1 and current_point[0] == "point3"
            else 2.0
        )
    }
    config = {
        "step_schedule": [2.0, 1.0],
        "max_cycles": 1,
        "roundness_tolerance_pct": 7.0,
        "restore_point": "",
    }

    DS_LaserPointing._automatic_search_worker(controller, config)

    assert controller._search_status == "finished"
    assert stored_candidates[0]["converged"] is True
    assert accepted_metadata == [{
        "client": "automatic-search",
        "automatic": True,
    }]
    assert controller._search_progress["acceptance_required"] is False
    assert controller._search_progress["accepted_reference_revision"] == 2
    assert [(item["point"], item["roundness_error_pct"])
            for item in controller._search_progress["verification"]] == [
        ("point3", 2.0), ("point6", 2.0)
    ]
    assert calls[:4] == [
        ("optimise", "near", 2.0), ("optimise", "far", 2.0),
        ("measure", "point3"), ("measure", "point6"),
    ]
    assert ("optimise", "near", 1.0) in calls


def test_automatic_worker_stops_after_four_stagnant_passes_following_baseline():
    controller = object.__new__(DS_LaserPointing)
    controller.devices = {"camera": type("Camera", (), {"isgrabbing": True})()}
    controller.ds_dict = {"Camera": "camera"}
    controller.pid_groups = {
        "near": ("point1", "point3"),
        "far": ("point4", "point6"),
    }
    controller._search_stop = Event()
    controller._search_pause = Event()
    controller._search_progress = {}
    controller._search_history = []
    controller._search_status = "running"
    controller._search_started_at = None
    controller._search_session_id = "session-stagnant"
    controller._pause_active = False
    controller.cgc = True
    controller._active_point = "point3"
    controller._capture_alignment_state = lambda: {
        "active_point": controller._active_point,
        "actuators": {},
        "optics": {},
    }
    stored_candidates = []
    controller._store_pending_reference = stored_candidates.append
    controller._accept_pending_alignment_reference = lambda _metadata: (
        pytest.fail("a stagnant result must not be saved automatically")
    )
    events = []
    controller._record_alignment_event = (
        lambda event_type, **details: events.append((event_type, details))
    )
    controller._raise_if_cancelled = lambda: None
    controller._validate_camera_verified_roles = lambda *_args: None
    controller._prepare_search_axes = lambda *_args: None
    controller._apply_point = lambda *_args: None
    controller._point_stages = lambda _config: [("sensitive", [
        ("near", ("point1", "point3")),
        ("far", ("point4", "point6")),
    ])]
    optimised_groups = []

    def optimise(group, _pair, _stage, _cycle, _step, _config, _origins):
        optimised_groups.append(group)
        return {"best_roundness_error_pct": 10.0}

    current_point = [""]
    controller._optimise_group = optimise
    controller._measure_aperture_cycle = lambda pair, _config: (
        current_point.__setitem__(0, pair[-1]) or (20.0, 20.0)
    )
    controller._read_beam_shape = lambda: {
        "roundness_error_pct": 10.0,
        "shape_centroid": [20.0, 20.0],
    }
    config = DS_LaserPointing._normalise_search_config({
        "step_schedule": [6.0, 5.0, 4.0, 3.0, 2.0, 1.0],
        "max_cycles": 2,
        "roundness_tolerance_pct": 7.0,
        "stagnation_pass_limit": 4,
        "stagnation_min_improvement_pct": 5.0,
    })

    DS_LaserPointing._automatic_search_worker(controller, config)

    assert optimised_groups == ["near", "far"] * 5
    assert stored_candidates == []
    assert controller._search_status == "finished; no roundness improvement"
    assert controller._search_progress["phase"] == "stopped_no_improvement"
    assert controller._search_progress["completed_passes"] == 5
    assert controller._search_progress["stagnant_passes"] == 4
    assert controller._search_progress["verification_metric"] == "roundness_error_pct"
    assert controller._search_progress["plateau_reference_error"] == 10.0
    assert controller._search_progress["current_alignment_kept"] is True
    assert controller._search_progress["acceptance_required"] is False
    assert controller.cgc is False
    assert events[-1][0] == "search_stopped_no_improvement"


def test_pause_and_continue_keep_the_same_search_worker():
    class RunningThread:
        @staticmethod
        def is_alive():
            return True

    controller = object.__new__(DS_LaserPointing)
    controller._search_thread = RunningThread()
    controller._search_pause = Event()
    controller._search_status = "running"
    controller._search_session_id = "session-1"
    events = []
    controller._record_alignment_event = (
        lambda event_type, **_details: events.append(event_type)
    )

    assert DS_LaserPointing.pause_automatic_search(controller) == 0
    assert controller._search_pause.is_set()
    assert controller._search_status == "pausing"
    assert controller._search_thread.is_alive()

    assert DS_LaserPointing.resume_automatic_search(controller) == 0
    assert not controller._search_pause.is_set()
    assert controller._search_status == "running"
    assert events == ["pause_requested", "resume_requested"]


def test_plain_cancel_requests_stop_without_restoring_current_alignment():
    class RunningThread:
        @staticmethod
        def is_alive():
            return True

    controller = object.__new__(DS_LaserPointing)
    controller._search_thread = RunningThread()
    controller._search_stop = Event()
    controller._search_pause = Event()
    controller._search_pause.set()
    controller._alignment_pending_reference = {}
    controller._search_status = "paused"
    controller._search_progress = {"phase": "paused"}
    controller._search_session_id = "session-1"
    controller.cgc = True
    events = []
    controller._record_alignment_event = (
        lambda event_type, **_details: events.append(event_type)
    )

    assert DS_LaserPointing.cancel_automatic_search(controller) == 0
    assert controller._search_stop.is_set()
    assert not controller._search_pause.is_set()
    assert controller._restore_on_cancel is False
    assert controller._search_status == "cancelling; keeping current"
    assert controller.cgc is False
    assert events == ["cancel_keep_current_requested"]


def test_plain_cancel_discards_pending_decision_without_hardware_restore():
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_thread = None
    controller._alignment_pending_reference = {
        "session_id": "session-2", "active_point": "point6"
    }
    controller.controller_rules = {"point6": {}}
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._search_status = "not converged; awaiting operator decision"
    controller._search_progress = {"phase": "not_converged"}
    controller._search_session_id = "session-2"
    cleared = []
    events = []

    def clear_pending():
        cleared.append(True)
        controller._alignment_pending_reference = {}

    controller._clear_pending_reference = clear_pending
    controller._record_alignment_event = (
        lambda event_type, **_details: events.append(event_type)
    )

    assert DS_LaserPointing.cancel_automatic_search(controller) == 0
    assert cleared == [True]
    assert controller._search_status == "cancelled; current alignment kept"
    assert controller._search_progress["phase"] == "cancelled_keep_current"
    assert controller._active_point == "point6"
    assert controller._actuator_initialization_status["group"] == 2
    assert events == ["completed_alignment_kept_without_reference"]


def test_pause_checkpoint_restores_in_progress_search_phase_on_continue():
    controller = object.__new__(DS_LaserPointing)
    controller._search_pause = Event()
    controller._search_pause.set()
    controller._search_stop = Event()
    controller._search_session_id = "session-1"
    controller._search_status = "pausing"
    controller._search_progress = {"phase": "measuring", "group": "near"}
    controller._pause_active = False
    events = []
    paused = Event()

    def record(event_type, **_details):
        events.append(event_type)
        if event_type == "paused":
            paused.set()

    controller._record_alignment_event = record
    worker = Thread(
        target=DS_LaserPointing._wait_if_paused, args=(controller,), daemon=True
    )
    worker.start()
    assert paused.wait(1)
    assert controller._search_status == "paused"
    controller._search_pause.clear()
    worker.join(1)

    assert not worker.is_alive()
    assert controller._search_status == "running"
    assert controller._search_progress["phase"] == "measuring"
    assert events == ["paused", "resumed"]


def test_cancel_restore_replays_all_captured_readbacks():
    controller = object.__new__(DS_LaserPointing)
    controller._search_stop = Event()
    controller._search_stop.set()
    controller._search_pause = Event()
    controller._search_session_id = "session-1"
    controller._search_progress = {}
    controller._active_point = "point6"
    controller._record_alignment_event = lambda *_args, **_kwargs: None
    controller._device_for_role = lambda role: role
    moves = []
    controller._move_single_axis = (
        lambda device, target, _config: moves.append((device, target))
    )
    controller._move_multi_axis = (
        lambda device, target, _config: moves.append((device, list(target)))
    )
    state = {
        "active_point": "point1",
        "actuators": {
            "ActuatorX1": {"position": 12.5},
            "ActuatorY1": {"position": -7.0},
        },
        "optics": {
            "CrimpingDiaphragm1": {
                "kind": "single_axis", "position": 40.0,
            },
            "TranslationStage1": {
                "kind": "multi_axis", "axis": 3, "position": -700.0,
            },
        },
    }

    DS_LaserPointing._restore_alignment_state(controller, state, {})

    assert moves == [
        ("ActuatorX1", 12.5),
        ("ActuatorY1", -7.0),
        ("CrimpingDiaphragm1", 40.0),
        ("TranslationStage1", [3, -700.0]),
    ]
    assert controller._active_point == "point1"
    assert controller._search_status == "cancelled and restored"
    assert controller._search_progress["phase"] == "restored_initial_state"


def test_accept_reference_appends_revision_without_erasing_history():
    controller = object.__new__(DS_LaserPointing)
    controller._search_thread = None
    controller._alignment_pending_reference = {
        "session_id": "session-2",
        "actuators": {"ActuatorX1": {"position": 5.0}},
    }
    old_reference = json.dumps({"session_id": "session-1", "revision": 1})
    controller._alignment_reference_history = [old_reference]
    controller._alignment_reference = json.loads(old_reference)
    controller._search_progress = {"phase": "finished"}
    controller._search_status = "awaiting acceptance"
    controller._search_session_id = "session-2"
    controller._search_config = {"position_tolerance": 0.05}
    controller._capture_alignment_state = lambda: {
        "actuators": {"ActuatorX1": {"position": 5.0}},
        "optics": {},
    }
    persisted = []
    controller._persist_alignment_properties = persisted.append
    controller._record_alignment_event = lambda *_args, **_kwargs: None
    controller._push_alignment_value = lambda *_args, **_kwargs: None

    revision = DS_LaserPointing.accept_alignment_reference(
        controller, json.dumps({"comment": "beam checked"})
    )

    assert revision == 2
    assert controller._alignment_reference["session_id"] == "session-2"
    assert controller._alignment_reference["acceptance"]["comment"] == "beam checked"
    assert controller._alignment_reference_history[0] == old_reference
    assert len(controller._alignment_reference_history) == 2
    assert persisted[0]["alignment_reference_history_property"][0] == old_reference
    assert controller._alignment_pending_reference == {}


def test_manual_alignment_can_be_saved_as_next_day_reference_without_search():
    controller = object.__new__(DS_LaserPointing)
    controller._search_thread = None
    controller._point_application_thread = None
    controller._alignment_pending_reference = {}
    controller._alignment_reference = {}
    controller._alignment_reference_history = []
    controller._search_config = {"position_tolerance": 0.05}
    controller._search_progress = {}
    controller._capture_alignment_state = lambda: {
        "active_point": "point6",
        "actuators": {
            "ActuatorX4": {"position": 12.5},
            "ActuatorY4": {"position": -3.0},
        },
        "optics": {},
    }
    persisted = []
    events = []
    controller._persist_alignment_properties = persisted.append
    controller._record_alignment_event = (
        lambda event_type, **details: events.append((event_type, details))
    )
    # Real PyTango replaces @attribute methods with non-callable descriptors.
    controller.alignment_reference_json = object()
    pushed = []
    controller._push_alignment_value = lambda *args: pushed.append(args)

    revision = DS_LaserPointing.save_current_alignment_reference(
        controller, json.dumps({"client": "pyqt5"})
    )

    assert revision == 1
    assert controller._alignment_reference["source"] == "manual"
    assert controller._alignment_reference["manual_reference"] is True
    assert controller._alignment_reference["acceptance"] == {
        "client": "pyqt5", "manual": True
    }
    assert controller._alignment_reference["actuators"][
        "ActuatorX4"
    ]["position"] == 12.5
    assert controller._search_status == "reference accepted"
    assert persisted[-1]["alignment_pending_reference_property"] == "{}"
    assert events[-1][0] == "reference_accepted"
    assert json.loads(dict(pushed)['alignment_reference_json']) == controller._alignment_reference


def test_reference_acceptance_detects_post_search_hardware_movement():
    controller = object.__new__(DS_LaserPointing)
    controller._search_config = {"position_tolerance": 0.05}

    mismatches = DS_LaserPointing._alignment_state_mismatches(
        controller,
        {
            "actuators": {"ActuatorY2": {"position": 10.0}},
            "optics": {
                "Shutter1": {
                    "kind": "flipper", "commanded_state": "UP_BLOCKED",
                },
            },
        },
        {
            "actuators": {"ActuatorY2": {"position": 10.2}},
            "optics": {
                "Shutter1": {
                    "kind": "flipper", "commanded_state": "DOWN_CLEAR",
                },
            },
        },
    )

    assert any("ActuatorY2 moved by 0.200" in item for item in mismatches)
    assert any("Shutter1 is DOWN_CLEAR" in item for item in mismatches)


def test_stopped_axis_readback_mismatch_fails_without_long_polling():
    class Axis:
        position = 0.0
        state = "ON"

        @staticmethod
        def move_axis_abs(_target):
            return None

    controller = object.__new__(DS_LaserPointing)
    controller._raise_if_cancelled = lambda: None
    controller._interruptible_sleep = lambda _delay: pytest.fail(
        "stopped mismatch must not be polled until the long motion timeout"
    )
    config = {
        "motion_timeout_s": 180.0,
        "motion_poll_s": 0.2,
        "position_tolerance": 0.05,
    }

    with pytest.raises(RuntimeError, match="stopped at 0.0, expected -1.0"):
        DS_LaserPointing._move_single_axis(controller, Axis(), -1.0, config)


def test_timed_out_blocking_move_is_accepted_after_direct_target_readback():
    class Axis:
        position = 10.0
        state = "ON"

        @staticmethod
        def move_axis_abs(_target):
            raise RuntimeError("API_DeviceTimedOut: Timeout (3000 mS) exceeded")

    controller = object.__new__(DS_LaserPointing)
    controller._raise_if_cancelled = lambda: None
    controller._interruptible_sleep = lambda _delay: pytest.fail(
        "target readback is already available"
    )

    DS_LaserPointing._move_single_axis(
        controller,
        Axis(),
        10.0,
        {
            "motion_timeout_s": 10.0,
            "motion_poll_s": 0.2,
            "position_tolerance": 0.05,
        },
    )


def test_non_timeout_move_exception_is_not_hidden():
    class Axis:
        @staticmethod
        def move_axis_abs(_target):
            raise RuntimeError("controller rejected target")

    controller = object.__new__(DS_LaserPointing)
    controller._search_stop = Event()

    with pytest.raises(RuntimeError, match="controller rejected target"):
        DS_LaserPointing._move_single_axis(
            controller,
            Axis(),
            10.0,
            {
                "motion_timeout_s": 10.0,
                "motion_poll_s": 0.2,
                "position_tolerance": 0.05,
            },
        )


def test_move_verification_bypasses_stale_taurus_position_cache():
    class Source(Enum):
        DEV = "DEV"
        CACHE_DEV = "CACHE_DEV"

    class Attribute:
        value = 40.0

    class Proxy:
        def __init__(self):
            self.source = Source.CACHE_DEV
            self.sources = []

        def get_source(self):
            return self.source

        def set_source(self, source):
            self.source = source
            self.sources.append(source)

        def read_attribute(self, name):
            assert name == "position"
            assert self.source == Source.DEV
            return Attribute()

        def state(self):
            assert self.source == Source.DEV
            return "ON"

    class Axis:
        position = 100.0
        state = "ON"

        def __init__(self):
            self.proxy = Proxy()

        @staticmethod
        def move_axis_abs(_target):
            return None

        def getDeviceProxy(self):
            return self.proxy

    controller = object.__new__(DS_LaserPointing)
    controller._raise_if_cancelled = lambda: None
    controller._interruptible_sleep = lambda _delay: pytest.fail(
        "fresh hardware readback already reached the target"
    )
    axis = Axis()

    DS_LaserPointing._move_single_axis(
        controller,
        axis,
        40.0,
        {
            "motion_timeout_s": 180.0,
            "motion_poll_s": 0.2,
            "position_tolerance": 0.05,
        },
    )

    assert axis.proxy.sources == [Source.DEV, Source.CACHE_DEV]


def test_working_point_accepts_mechanical_fully_open_diaphragm_stop():
    controller = object.__new__(DS_LaserPointing)
    controller.controller_rules = {
        "working": {"CrimpingDiaphragm1": 100.0}
    }
    controller.ds_dict = {"CrimpingDiaphragm1": "iris"}
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._raise_if_cancelled = lambda: None

    class Diaphragm:
        position = 99.031
        state = "ON"

        @staticmethod
        def move_axis_abs(_target):
            return None

    controller._device_for_role = lambda _role: Diaphragm()
    controller._interruptible_sleep = lambda _delay: pytest.fail(
        "99-100% is already the mechanical fully-open range"
    )

    DS_LaserPointing._apply_point(
        controller,
        "working",
        {
            "motion_timeout_s": 1.0,
            "motion_poll_s": 0.01,
            "position_tolerance": 0.05,
        },
    )

    assert controller._active_point == "working"


def test_manual_point_selection_unlocks_pair_without_moving_optical_hardware():
    controller = object.__new__(DS_LaserPointing)
    controller._search_lock = Lock()
    controller._search_thread = None
    controller._point_application_thread = None
    controller.controller_rules = {"point1": {"CrimpingDiaphragm1": 40.0}}
    controller._active_point = ""
    controller._actuator_initialization_status = {}
    controller._search_progress = {}
    controller._device_for_role = lambda _role: pytest.fail(
        "manual selection must not access optical hardware"
    )

    result = DS_LaserPointing.select_manual_point(controller, "point1")

    assert result == 0
    assert controller._active_point == "point1"
    assert controller._actuator_initialization_status["group"] == 1
    assert controller._search_progress["phase"] == "manual_point_selected"


def test_pattern_search_converges_without_assuming_linear_response():
    def objective(position):
        x, y = position
        # Cross terms and a small ripple mimic coupled, non-linear optics.
        return hypot(x + 0.2 * y - 2.6, y + 0.1 * x + 1.4) + 0.02 * abs(x * y)

    result = bounded_pattern_search(
        objective,
        start=(0.0, 0.0),
        bounds=((-8.0, 8.0), (-8.0, 8.0)),
        parameters=SearchParameters(
            initial_step=2.0,
            minimum_step=0.125,
            tolerance_px=0.35,
            max_evaluations=80,
        ),
    )

    assert result.converged
    assert result.best_score <= 0.35
    assert result.evaluations <= 80


def test_pattern_search_never_proposes_outside_bounds():
    observed = []

    def objective(position):
        observed.append(position)
        return hypot(position[0] - 100.0, position[1] + 100.0)

    result = bounded_pattern_search(
        objective,
        start=(9.5, -9.5),
        bounds=((8.0, 10.0), (-10.0, -8.0)),
        parameters=SearchParameters(
            initial_step=5.0,
            minimum_step=0.25,
            tolerance_px=0.0,
            max_evaluations=20,
        ),
    )

    assert result.evaluations == len(observed)
    assert all(8.0 <= x <= 10.0 and -10.0 <= y <= -8.0 for x, y in observed)


def test_pattern_search_applies_a_smaller_learned_limit_during_same_run():
    observed = []
    learned_limit = [0.5]

    def objective(position):
        observed.append(position)
        if position == (0.5, 0.0):
            learned_limit[0] = 0.25
        return 10.0

    bounded_pattern_search(
        objective,
        start=(0.0, 0.0),
        bounds=((-20.0, 20.0), (-20.0, 20.0)),
        parameters=SearchParameters(
            initial_step=10.0,
            minimum_step=10.0,
            tolerance_px=0.0,
            max_evaluations=5,
            step_schedule=(10.0,),
            probe_repetitions=1,
        ),
        step_limit=lambda: learned_limit[0],
    )

    assert observed == [
        (0.0, 0.0),
        (0.5, 0.0),
        (-0.25, 0.0),
        (0.0, 0.25),
        (0.0, -0.25),
    ]


def test_pattern_search_stops_one_actuator_group_after_five_plateau_probes():
    observed = []

    result = bounded_pattern_search(
        lambda position: observed.append(position) or 20.0,
        start=(0.0, 0.0),
        bounds=((-20.0, 20.0), (-20.0, 20.0)),
        parameters=SearchParameters(
            initial_step=2.0,
            minimum_step=0.125,
            tolerance_px=7.0,
            max_evaluations=20,
            plateau_evaluations=5,
            plateau_min_improvement=5.0,
        ),
    )

    assert result.reason == "plateau"
    assert result.evaluations == 6
    assert len(observed) == 6
    assert result.best_score == 20.0


def test_five_percent_cumulative_improvement_resets_local_plateau_counter():
    scores = iter((20.0, 18.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0))

    result = bounded_pattern_search(
        lambda _position: next(scores),
        start=(0.0, 0.0),
        bounds=((-20.0, 20.0), (-20.0, 20.0)),
        parameters=SearchParameters(
            initial_step=2.0,
            minimum_step=0.125,
            tolerance_px=7.0,
            max_evaluations=20,
            plateau_evaluations=5,
            plateau_min_improvement=5.0,
        ),
    )

    assert result.reason == "plateau"
    assert result.evaluations == 8
    assert result.best_score == 15.0


def test_cam2_point6_uses_persistent_adaptive_half_step_safety_limit():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "manip/V0/Cam2_V0"}
    controller._adaptive_search_model = {}
    persisted = []
    controller._persist_alignment_properties = persisted.append
    config = DS_LaserPointing._normalise_search_config({
        "adaptive_min_step": 2.0,
    })

    assert DS_LaserPointing._adaptive_step_limit(
        controller, "group2", "point6", 10.0, config
    ) == 0.5
    assert DS_LaserPointing._adaptive_probe_repetitions(
        controller, "point6", config
    ) == 1

    learning_config = DS_LaserPointing._normalise_search_config({
        "adaptive_min_step": 0.125,
    })

    DS_LaserPointing._learn_from_probe(
        controller,
        "group2",
        "point6",
        ("ActuatorX4", "ActuatorY4"),
        (0.0, 0.0),
        (0.5, 0.0),
        8.0,
        None,
        {"shape_centroid": [40.0, 40.0]},
        None,
        False,
        10.0,
        learning_config,
        error="beam disappeared",
    )

    key = "manip/v0/cam2_v0|point6|group2"
    model = controller._adaptive_search_model[key]
    # A user-configured adaptive floor cannot override the hard 0.5 limit,
    # while loss of visibility halves the next permitted probe.
    assert model["maximum_step"] == 0.5
    assert model["safe_step"] == 0.25
    assert model["last_probe"]["visible"] is False
    assert model["failed_visibility_probes"] == 1
    assert "adaptive_search_model_property" in persisted[-1]


@pytest.mark.parametrize("score_after", [8.05, 9.0, 25.0])
def test_visible_worse_probe_does_not_collapse_persistent_safety_step(score_after):
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "manip/V0/Cam2_V0"}
    controller._adaptive_search_model = {}
    controller._persist_alignment_properties = lambda _properties: None
    config = DS_LaserPointing._normalise_search_config({})

    for index in range(8):
        DS_LaserPointing._learn_from_probe(
            controller, "group2", "point6",
            ("ActuatorX4", "ActuatorY4"),
            (0.0, 0.0), (0.5 if index % 2 else -0.5, 0.0),
            8.0, score_after,
            {"shape_centroid": [40.0, 40.0]},
            {"shape_centroid": [40.2, 40.1]},
            True, 10.0, config,
        )

    model = controller._adaptive_search_model["manip/v0/cam2_v0|point6|group2"]
    assert model["safe_step"] == 0.5
    assert model["successful_probes"] == 8
    assert model["failed_visibility_probes"] == 0
    assert DS_LaserPointing._adaptive_step_limit(
        controller, "group2", "point6", 10.0, config
    ) == 0.5


def test_visible_worse_probe_preserves_an_existing_visibility_backoff():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "manip/V0/Cam2_V0"}
    key = "manip/v0/cam2_v0|point6|group2"
    controller._adaptive_search_model = {key: {
        "safe_step": 0.25, "failed_visibility_probes": 1, "axes": {},
    }}
    controller._persist_alignment_properties = lambda _properties: None
    config = DS_LaserPointing._normalise_search_config({})

    DS_LaserPointing._learn_from_probe(
        controller, "group2", "point6", ("ActuatorX4", "ActuatorY4"),
        (0.0, 0.0), (0.25, 0.0), 8.0, 12.0,
        {"shape_centroid": [40.0, 40.0]},
        {"shape_centroid": [40.2, 40.1]}, True, 10.0, config,
    )

    assert controller._adaptive_search_model[key]["safe_step"] == 0.25
    assert controller._adaptive_search_model[key]["failed_visibility_probes"] == 1


def test_adaptive_model_remembers_effect_and_prioritises_good_direction():
    controller = object.__new__(DS_LaserPointing)
    controller.ds_dict = {"Camera": "manip/V0/Cam2_V0"}
    controller._adaptive_search_model = {}
    controller._persist_alignment_properties = lambda _properties: None
    config = DS_LaserPointing._normalise_search_config({
        "adaptive_min_step": 0.125,
    })

    DS_LaserPointing._learn_from_probe(
        controller,
        "group2",
        "point6",
        ("ActuatorX4", "ActuatorY4"),
        (0.0, 0.0),
        (-0.5, 0.0),
        9.0,
        6.0,
        {"shape_centroid": [40.0, 40.0]},
        {"shape_centroid": [40.2, 39.9]},
        True,
        10.0,
        config,
    )

    order = DS_LaserPointing._adaptive_direction_order(
        controller,
        "group2",
        "point6",
        ("ActuatorX4", "ActuatorY4"),
    )
    key = "manip/v0/cam2_v0|point6|group2"
    statistics = controller._adaptive_search_model[key]["axes"][
        "ActuatorX4"
    ]["negative"]
    assert statistics["mean_improvement_per_step"] == pytest.approx(6.0)
    assert order[0] == (-1.0, 0.0)


def test_pattern_search_honours_cancellation_before_moving():
    calls = []

    result = bounded_pattern_search(
        lambda position: calls.append(position) or 1.0,
        start=(4.0, 5.0),
        bounds=((0.0, 10.0), (0.0, 10.0)),
        cancelled=lambda: True,
    )

    assert calls == []
    assert result.reason == "cancelled"
    assert result.evaluations == 0
    assert result.best_position == (4.0, 5.0)


def test_repeated_directional_probe_crosses_mount_stiction():
    observed = []

    def objective(position):
        observed.append(position)
        x, y = position
        # The optical mount does not respond to the first +10 motor movement;
        # the second addition releases it and produces an optical change.
        optical_x = 0.0 if abs(x) < 15.0 else x
        return hypot(optical_x - 20.0, y)

    result = bounded_pattern_search(
        objective,
        start=(0.0, 0.0),
        bounds=((-30.0, 30.0), (-30.0, 30.0)),
        parameters=SearchParameters(
            initial_step=10.0,
            minimum_step=10.0,
            tolerance_px=0.1,
            max_evaluations=12,
            step_schedule=(10.0,),
            probe_repetitions=3,
            unchanged_response_tolerance_px=0.1,
        ),
    )

    assert (10.0, 0.0) in observed
    assert (20.0, 0.0) in observed
    assert result.converged
    assert result.best_position == (20.0, 0.0)


def test_optical_signature_prevents_false_stiction_from_equal_scores():
    observed = []
    signature = [5.0, 0.0]

    def objective(position):
        observed.append(position)
        if position == (0.0, 0.0):
            signature[:] = [5.0, 0.0]
        elif position == (10.0, 0.0):
            # Same scalar error, but a clearly changed optical centroid vector.
            signature[:] = [0.0, 5.0]
        else:
            signature[:] = [position[0], position[1]]
        return hypot(*signature)

    bounded_pattern_search(
        objective,
        start=(0.0, 0.0),
        bounds=((-30.0, 30.0), (-30.0, 30.0)),
        parameters=SearchParameters(
            initial_step=10.0,
            minimum_step=10.0,
            tolerance_px=0.0,
            max_evaluations=8,
            step_schedule=(10.0,),
            probe_repetitions=3,
            unchanged_response_tolerance_px=0.25,
        ),
        response_signature=lambda: tuple(signature),
    )

    assert (10.0, 0.0) in observed
    assert (20.0, 0.0) not in observed


@pytest.mark.parametrize(
    "parameters",
    [
        SearchParameters(initial_step=0.0),
        SearchParameters(initial_step=1.0, minimum_step=2.0),
        SearchParameters(max_evaluations=0),
        SearchParameters(step_schedule=(10.0, 6.0, 6.0)),
        SearchParameters(probe_repetitions=0),
        SearchParameters(plateau_evaluations=-1),
        SearchParameters(plateau_min_improvement=-1.0),
    ],
)
def test_invalid_search_parameters_are_rejected(parameters):
    with pytest.raises(ValueError):
        bounded_pattern_search(
            lambda _position: 0.0,
            start=(0.0, 0.0),
            bounds=((-1.0, 1.0), (-1.0, 1.0)),
            parameters=parameters,
        )
