"""Registration regression coverage with a database recorder and no devices."""

from pathlib import Path
import runpy
import sys
from types import SimpleNamespace


def test_power_only_registration_covers_required_v0_axes(monkeypatch):
    writes = {}

    class DatabaseRecorder:
        def put_device_property(self, device, properties):
            writes[device.lower()] = properties

    monkeypatch.delenv('PYCONLYSE_V0_DEVELOPMENT_SKIP_DV04', raising=False)
    monkeypatch.setitem(sys.modules, 'tango', SimpleNamespace(Database=DatabaseRecorder, DbDevInfo=SimpleNamespace))
    root = Path(__file__).resolve().parents[2]
    registration = runpy.run_path(str(root / 'DeviceServers/motion/standa/add_ds_STANDA.py'))
    config = runpy.run_path(str(root / 'web/backend/pump_probe_v0_config.py'))
    registration['main'](power_dependencies_only=True)
    required = {name.lower() for name in config['V0_REQUIRED_STANDA_DEVICES']}
    optional = {name.lower() for name in config['V0_OPTIONAL_STANDA_DEVICES']}
    assert set(writes) == required | registration['ALIGNMENT_STANDA_DEVICES']
    assert not set(writes) & optional
    for properties in writes.values():
        assert properties['power_dependency_device'] == 'manip/V0/PDU_VO'
        assert properties['power_dependency_output_id'] == 3
        assert properties['power_dependency_auto_turn_on'] == 1
