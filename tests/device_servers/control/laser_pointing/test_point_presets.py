import ast
import json
from threading import Lock

import pytest

from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


def controller():
    item = object.__new__(DS_LaserPointing)
    item._search_lock = Lock()
    item._search_thread = None
    item._point_application_thread = None
    item._active_point = 'point1'
    item.controller_rules = {
        'point1': {'MainLaserDiaphragm1': 10, 'CrimpingDiaphragm1': 15,
                   'Shutter1': -1, 'TranslationStage1': (3, -700)},
        'working': {'MainLaserDiaphragm1': 100},
    }
    item.ds_dict = {role: role for role in item.controller_rules['point1']}
    writes, events = [], []
    item._persist_alignment_properties = writes.append
    item._record_alignment_event = lambda *args, **kwargs: events.append((args, kwargs))
    return item, writes, events


def update(item, settings, **extra):
    return item.update_controller_point(json.dumps({
        'point': 'point1', 'settings': settings,
        'expected_settings': item.controller_rules['point1'], **extra,
    }))


def test_preset_update_persists_only_selected_aperture_without_motion():
    item, writes, events = controller()
    result = json.loads(update(item, {'MainLaserDiaphragm1': 60}))
    assert result['settings']['MainLaserDiaphragm1'] == 60
    persisted = ast.literal_eval(writes[0]['controller_rules'])
    assert persisted == item.controller_rules
    assert persisted['point1']['CrimpingDiaphragm1'] == 15
    assert persisted['point1']['TranslationStage1'] == (3, -700)
    assert persisted['point1']['Shutter1'] == -1
    assert item._active_point == ''
    assert item._actuator_initialization_status['group'] == 0
    assert events[0][0] == ('point_preset_updated',)


@pytest.mark.parametrize('value', [-1, 101, float('nan'), float('inf'), True, '40'])
def test_invalid_targets_do_not_change_runtime_or_database(value):
    item, writes, _ = controller()
    with pytest.raises(ValueError):
        update(item, {'MainLaserDiaphragm1': value})
    assert writes == []
    assert item.controller_rules['point1']['MainLaserDiaphragm1'] == 10


@pytest.mark.parametrize('role', ['Shutter1', 'TranslationStage1', 'UnknownDiaphragm'])
def test_routing_axes_and_unregistered_roles_are_not_edited(role):
    item, writes, _ = controller()
    with pytest.raises(ValueError, match='editable aperture'):
        update(item, {role: 50})
    assert writes == []


def test_stale_editor_does_not_overwrite_another_operator():
    item, writes, _ = controller()
    with pytest.raises(RuntimeError, match='settings changed'):
        update(item, {'MainLaserDiaphragm1': 60}, expected_settings={})
    assert writes == []


def test_database_failure_leaves_old_runtime_and_active_point():
    item, _, _ = controller()
    def fail(_):
        raise RuntimeError('database unavailable')
    item._persist_alignment_properties = fail
    with pytest.raises(RuntimeError, match='database unavailable'):
        update(item, {'MainLaserDiaphragm1': 60})
    assert item.controller_rules['point1']['MainLaserDiaphragm1'] == 10
    assert item._active_point == 'point1'


@pytest.mark.parametrize('activity', ['search', 'point', 'cgc', 'pending'])
def test_alignment_activity_blocks_preset_editing(activity):
    item, writes, _ = controller()
    if activity == 'search':
        item._search_is_running = lambda: True
    elif activity == 'point':
        item._point_application_is_running = lambda: True
    elif activity == 'cgc':
        item.cgc = True
    else:
        item._alignment_pending_reference = {'point': 'point1'}
    with pytest.raises(RuntimeError):
        update(item, {'MainLaserDiaphragm1': 60})
    assert writes == []
