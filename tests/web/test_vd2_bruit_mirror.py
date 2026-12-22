from types import SimpleNamespace

import pytest

from tests.web import test_pump_probe_vd2_api  # Load the Web backend test module path.
from vd2_bruit_mirror import darken_continuous_lamp
from vd2_measurement_protocol import Vd2ProtocolError


def mirror_at(position=50, *, can_restore=True, flash_permit=False):
    moves = []
    stage = {"state": "ON", "position_mm": position, "minimum_mm": 0, "maximum_mm": 50.8}

    def move(command, target):
        assert command == "MoveAbsoluteMm"
        moves.append(target)
        if target != position or can_restore:
            stage["position_mm"] = target

    flash = SimpleNamespace(status=lambda: {"managed": False, "relay_requested": flash_permit})
    proxy = SimpleNamespace(set_timeout_millis=lambda _: None, command_inout=move)
    api = SimpleNamespace(
        _zaber_stage_state=lambda: stage.copy(), _flash_lamp=flash, DeviceProxy=lambda _: proxy,
        ZABER_FLASH_LAMP_MM=0, ZABER_CONTINUOUS_LAMP_MM=50, ZABER_PRESET_TOLERANCE_MM=.05,
        ZABER_STAGE_DEVICE="zaber",
    )
    return api, moves, stage


@pytest.mark.parametrize("capture_fails", [False, True])
def test_dark_mirror_restores_before_handoff(capture_fails):
    api, moves, stage = mirror_at(49.99)
    steps = []

    def capture():
        with darken_continuous_lamp(api, lambda **change: steps.append(change["lamp_step"])):
            assert stage["position_mm"] == 25
            if capture_fails:
                raise RuntimeError("capture failed")

    if capture_fails:
        with pytest.raises(RuntimeError, match="capture failed"):
            capture()
    else:
        capture()
    assert moves == [25, 49.99]
    assert steps == ["blocking_light", None, "restoring_light", None]


def test_restore_failure_prevents_handoff():
    api, moves, _ = mirror_at(can_restore=False)
    with pytest.raises(Vd2ProtocolError, match="Could not restore the continuous-lamp mirror"):
        with darken_continuous_lamp(api, lambda **_: None):
            pass
    assert moves == [25, 50]


@pytest.mark.parametrize(("position", "flash_permit"), [(0, False), (50, True)])
def test_requires_continuous_position_and_flash_off(position, flash_permit):
    api, moves, _ = mirror_at(position, flash_permit=flash_permit)
    with pytest.raises(Vd2ProtocolError):
        with darken_continuous_lamp(api, lambda **_: None):
            pytest.fail("Bruit should not start with the wrong source")
    assert moves == []
