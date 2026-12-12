"""Software-only tests for unverified VD2 releases and passive startup."""

import json
import sys
from types import SimpleNamespace

import pytest

from tests.unit.test_vd2_coordinator import rig as vd2_rig

rig = vd2_rig


def test_partial_coordinator_init_reports_database_fault_without_opening_devices(rig, monkeypatch):
    vd2, events, *_ = rig
    module = sys.modules[type(vd2).__module__]

    def denied(_path):
        raise PermissionError('synthetic timing database access refused')

    with monkeypatch.context() as patch:
        patch.setattr(module, 'Vd2TimingStore', denied)
        with pytest.raises(PermissionError, match='access refused'):
            vd2.init_device()
    failure = json.loads(vd2.GetState())
    assert failure['state'] == 'FAULT' and 'timing database unavailable' in failure['error']
    assert events == []


def test_passive_coordinator_poll_with_camera_power_unavailable(rig, monkeypatch):
    vd2, events, *_ = rig
    reads = []

    def unpowered(name, timeout=6000):
        assert name == vd2.camera_pdu_device
        reads.append(name)
        return SimpleNamespace(ids=[1, 2], states=[0, 0])

    monkeypatch.setattr(vd2, '_proxy', unpowered)
    assert vd2._outlet_power(vd2.camera_pdu_device, outlet=2) is False
    vd2.init_device()
    for _ in range(3):
        state = json.loads(vd2.GetState())
        assert state['phase'] == 'idle' and state['frames'] == 0
    assert reads == [vd2.camera_pdu_device] and events == []


def test_timed_out_coordinator_release_retains_camera_and_allows_two_recovery_cycles(rig, monkeypatch):
    vd2, events, ccd, *_ = rig
    tango = sys.modules['tango']
    finalizations = []
    monkeypatch.setattr(tango.server.Device, 'delete_device', lambda self: finalizations.append(self), raising=False)
    vd2.PrepareStandard()
    vd2.StartLiveWithShutters()
    assert vd2._camera is ccd
    execute = ccd.command_inout

    def timeout(command, value=None):
        if command == 'CloseReadout':
            raise TimeoutError('synthetic DCAM release timed out')
        return execute(command, value)

    with monkeypatch.context() as patch:
        patch.setattr(ccd, 'command_inout', timeout)
        with pytest.raises(RuntimeError, match='release timed out'):
            vd2.delete_device()
        before = list(events)
        with pytest.raises(RuntimeError, match='release unverified'):
            vd2.init_device()
        fault = json.loads(vd2.GetState())
        assert fault['state'] == 'FAULT' and 'release timed out' in fault['error']
        assert finalizations == [] and vd2._camera is ccd and events == before
    vd2.delete_device()
    for _ in range(2):
        before = list(events)
        vd2.init_device()
        assert json.loads(vd2.GetState())['state'] == 'ON'
        assert events == before
        vd2.PrepareStandard()
        vd2.StartLiveWithShutters()
        vd2.delete_device()
        before = list(events)
        vd2.delete_device()
        assert events == before and not ccd.AcquisitionActive and ccd.current_state == tango.DevState.OFF
    assert len(finalizations) == 5
