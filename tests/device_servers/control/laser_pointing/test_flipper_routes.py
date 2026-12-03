"""Two-screen preset routing using registration literals and fake devices only."""

import ast
from collections import OrderedDict
from copy import deepcopy
from enum import Enum
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


def defaults(camera):
    path=Path(__file__).resolve().parents[4]/'DeviceServers/control/laser_pointing/add_ds_LaserPointing.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    expression=next(node.value for node in tree.body if isinstance(node,ast.Assign)
                    and any(isinstance(target,ast.Name) and target.id=='names' for target in node.targets))
    # Evaluate only literal configuration + OrderedDict constructors. Never
    # import/run the registration script or construct its Tango Database.
    assert all(isinstance(node.func,ast.Name) and node.func.id=='od'
               for node in ast.walk(expression) if isinstance(node,ast.Call))
    names=eval(compile(ast.Expression(expression),str(path),'eval'),{'__builtins__':{},'od':OrderedDict})
    return deepcopy(names[f'LaserPointingV0_Cam{camera}'])


@pytest.fixture
def route_controller(monkeypatch):
    class InlineThread:
        def __init__(self,target,args,**kwargs):
            self.target,self.args=target,args
        def start(self):
            self.target(*self.args)
        def is_alive(self):
            return False
    monkeypatch.setitem(DS_LaserPointing.apply_controller_point.__globals__,'Thread',InlineThread)
    monkeypatch.setattr(DS_LaserPointing,'device_name',property(lambda _:'offline-two-screen-route'))
    def build(camera,fail_role=None):
        registration=defaults(camera)
        c=object.__new__(DS_LaserPointing)
        c.ds_dict,c.controller_rules=registration[3],registration[5]
        c._search_lock,c._search_stop=Lock(),Event()
        c._search_is_running=lambda:False
        c._point_application_is_running=lambda:False
        c._alignment_acceptance_is_pending=lambda:False
        c._search_config={'mode':'source_staged','position_tolerance':.05}
        c._raise_if_cancelled=lambda:None
        c._active_point,c._search_progress='',{}
        c._actuator_initialization_status={}
        events,errors=[],[]
        c.error=errors.append
        class Flipper:
            position=0. # Position is not evidence of the physical flipper state.
            state='ON'
            hardware_connection_state='READY'
            initialization_state='SUCCEEDED'
            def __init__(self,role):
                self.role=role
                self.commanded_flipper_state=('DOWN_CLEAR' if role==('Shutter1' if camera==1 else 'Shutter2')
                                               else 'UP_BLOCKED')
            def move_axis_abs(self,target):
                events.append(('flipper',self.role,float(target)))
                self.commanded_flipper_state=('UNKNOWN' if self.role==fail_role else
                                             'UP_BLOCKED' if target==-1 else 'DOWN_CLEAR')
                return 0
        devices={role:Flipper(role) if role.startswith('Shutter') else SimpleNamespace(
                    role=role,state='ON',hardware_connection_state='READY',initialization_state='SUCCEEDED')
                 for role in c.ds_dict}
        c._device_for_role=devices.__getitem__
        def fresh(device):
            events.append(('read',device.role,device.commanded_flipper_state))
            return device.commanded_flipper_state
        c._fresh_flipper_command_state=fresh
        c._move_single_axis=lambda device,target,_cfg:events.append(('optic',device.role,target))
        c._move_multi_axis=lambda device,target,_cfg:events.append(('optic',device.role,target))
        return SimpleNamespace(controller=c,devices=devices,events=events,errors=errors)
    return build


@pytest.mark.parametrize('camera',[1,2])
def test_registration_has_both_screen_roles_and_explicit_numbered_and_working_targets(camera):
    registration=defaults(camera)
    assert registration[3]['Shutter1']=='manip/V0/s1'
    assert registration[3]['Shutter2']=='manip/V0/s2'
    assert registration[4]['Shutters']==('Shutter1','Shutter2')
    for number in range(1,7):
        rule=registration[5][f'point{number}']
        assert rule['MainLaserDiaphragm1']==9.
        assert (rule['Shutter1'],rule['Shutter2'])==((-1,1) if camera==1 else (1,-1))
    assert registration[5]['working']['MainLaserDiaphragm1']==100
    assert (registration[5]['working']['Shutter1'],registration[5]['working']['Shutter2'])==(1,1)


@pytest.mark.parametrize('camera',[1,2])
@pytest.mark.parametrize('number',range(1,7))
def test_public_numbered_preset_confirms_interceptor_before_clearing_other_screen(route_controller,camera,number):
    sim=route_controller(camera)
    point=f'point{number}'
    assert sim.controller.apply_controller_point(point)==0
    up,down=('Shutter1','Shutter2') if camera==1 else ('Shutter2','Shutter1')
    assert [event for event in sim.events if event[0]=='flipper']==[('flipper',up,-1.),('flipper',down,1.)]
    assert sim.events.index(('read',up,'UP_BLOCKED')) < sim.events.index(('flipper',down,1.))
    assert ('optic','MainLaserDiaphragm1',9.) in sim.events
    assert not any(event[0]=='optic' and event[1].startswith('Actuator') for event in sim.events)
    assert sim.controller._active_point==point
    assert sim.controller._search_progress['phase']=='manual_point_complete' and sim.errors==[]


@pytest.mark.parametrize('camera',[1,2])
@pytest.mark.parametrize('failed',['interceptor','other'])
def test_unconfirmed_screen_never_publishes_point_complete_or_moves_optics(route_controller,camera,failed):
    up,down=('Shutter1','Shutter2') if camera==1 else ('Shutter2','Shutter1')
    sim=route_controller(camera,fail_role=up if failed=='interceptor' else down)
    sim.controller.apply_controller_point('point1')
    commands=[event for event in sim.events if event[0]=='flipper']
    if failed=='interceptor':
        assert commands==[('flipper',up,-1.)] # The upstream path remains intercepted.
    assert not any(event[0]=='optic' for event in sim.events)
    assert sim.controller._active_point=='' and sim.controller._search_progress['phase']=='manual_point_error'
    assert sim.errors


@pytest.mark.parametrize('camera',[1,2])
def test_working_keeps_waveplate_and_apertures_before_both_screens_down(route_controller,camera):
    sim=route_controller(camera)
    for role in ('Shutter1','Shutter2'):
        sim.devices[role].commanded_flipper_state='UP_BLOCKED'
    sim.controller.apply_controller_point('working')
    optics=[i for i,event in enumerate(sim.events) if event[0]=='optic']
    lowering=[i for i,event in enumerate(sim.events) if event[0]=='flipper']
    assert any(sim.events[i][1]=='HalfWavePlate1' for i in optics)
    assert max(optics)<min(lowering)
    assert [sim.events[i] for i in lowering]==[('flipper','Shutter1',1.),('flipper','Shutter2',1.)]
    assert all(sim.devices[role].commanded_flipper_state=='DOWN_CLEAR' for role in ('Shutter1','Shutter2'))


@pytest.mark.parametrize('failure',['missing_device','missing_target','wrong_target'])
def test_incomplete_or_wrong_registered_route_rejects_before_any_command(route_controller,failure):
    sim=route_controller(1)
    if failure=='missing_device':
        del sim.controller.ds_dict['Shutter2']
    elif failure=='missing_target':
        del sim.controller.controller_rules['point1']['Shutter2']
    else:
        sim.controller.controller_rules['point1']['Shutter2']=-1
    sim.controller.apply_controller_point('point1')
    assert sim.events==[]
    assert sim.controller._active_point=='' and sim.controller._search_progress['phase']=='manual_point_error'


def standby_optic(sim,role,result=0,becomes_ready=True):
    device=sim.devices[role]
    device.state='STANDBY'
    device.hardware_connection_state='CONNECTED'
    device.initialization_state='NOT_REQUESTED'
    def turn_on():
        sim.events.append(('initialise',role))
        if becomes_ready:
            device.state='ON'
            device.hardware_connection_state='READY'
            device.initialization_state='SUCCEEDED'
        return result
    device.turn_on=turn_on
    return device


def test_public_preset_initialises_standby_s2_d3_waveplate_before_any_optical_command(route_controller):
    sim=route_controller(2)
    roles=('Shutter2','CrimpingDiaphragm2','HalfWavePlate1','TranslationStage1')
    for role in roles:
        standby_optic(sim,role)
    # Presets must not initialise the alignment axes or camera.
    for role,device in sim.devices.items():
        if role=='Camera' or role.startswith('Actuator'):
            device.state='FAULT'
            device.hardware_connection_state='DISCONNECTED'
            device.turn_on=lambda:pytest.fail('non-preset device was initialised')
    sim.controller.apply_controller_point('point1')
    initialised=[event[1] for event in sim.events if event[0]=='initialise']
    assert set(initialised)==set(roles) and len(initialised)==len(roles)
    last_init=max(i for i,event in enumerate(sim.events) if event[0]=='initialise')
    first_move=min(i for i,event in enumerate(sim.events) if event[0] in ('flipper','optic'))
    assert last_init<first_move
    assert sim.events.index(('read','Shutter2','UP_BLOCKED'))<sim.events.index(('flipper','Shutter1',1.))
    assert sim.controller._search_progress['phase']=='manual_point_complete'


def test_on_preset_optics_do_not_receive_turn_on(route_controller):
    sim=route_controller(2)
    for device in sim.devices.values():
        device.turn_on=lambda:pytest.fail('ready device was reinitialised')
    sim.controller.apply_controller_point('point4')
    assert sim.controller._search_progress['phase']=='manual_point_complete'


def test_previously_ready_screen_is_rechecked_after_other_optic_initialisation(route_controller):
    sim=route_controller(2)
    device=standby_optic(sim,'HalfWavePlate1')
    original=device.turn_on
    def turn_on():
        result=original()
        sim.devices['Shutter2'].state='MOVING'
        return result
    device.turn_on=turn_on
    sim.controller.apply_controller_point('point1')
    assert not any(event[0] in ('flipper','optic') for event in sim.events)
    assert sim.controller._search_progress['phase']=='manual_point_error'
    assert 'Shutter2 is no longer ready' in sim.controller._search_progress['message']


@pytest.mark.parametrize('role',['Shutter2','CrimpingDiaphragm2','HalfWavePlate1','TranslationStage1'])
@pytest.mark.parametrize('failure',['command_error','not_ready'])
def test_initialisation_failure_keeps_route_and_all_optics_unmoved(route_controller,role,failure):
    sim=route_controller(2)
    standby_optic(sim,role,result='transport failed' if failure=='command_error' else 0,
                  becomes_ready=failure=='command_error')
    sim.controller.apply_controller_point('point1')
    assert not any(event[0] in ('flipper','optic') for event in sim.events)
    assert [event for event in sim.events if event[0]=='initialise']==[('initialise',role)]
    assert sim.controller._active_point==''
    assert sim.controller._search_progress['phase']=='manual_point_error'
    assert role in sim.controller._search_progress['message']


@pytest.mark.parametrize('state,connection,initialization',[
    ('STANDBY','DISCONNECTED','NOT_REQUESTED'),
    ('STANDBY','CONNECTED','FAILED'),
    ('MOVING','READY','SUCCEEDED'),
    ('ON','READY','FAILED'),
    ('UNKNOWN','CONNECTED','NOT_REQUESTED'),
])
def test_unavailable_or_moving_optic_rejects_before_any_init_or_route(route_controller,state,connection,initialization):
    sim=route_controller(2)
    standby_optic(sim,'Shutter2')
    device=sim.devices['CrimpingDiaphragm2']
    device.state,device.hardware_connection_state,device.initialization_state=state,connection,initialization
    sim.controller.apply_controller_point('point1')
    assert sim.events==[]
    assert sim.controller._search_progress['phase']=='manual_point_error'


def test_fresh_preset_readiness_uses_direct_source_and_restores_proxy_source():
    class Source(Enum):
        CACHE=0
        DEV=1
    class Proxy:
        source=Source.CACHE
        def get_source(self):return self.source
        def set_source(self,value):self.source=value
        def state(self):
            assert self.source is Source.DEV
            return 'ON'
        def read_attribute(self,name):
            assert self.source is Source.DEV
            return SimpleNamespace(value={'hardware_connection_state':'READY',
                                         'initialization_state':'SUCCEEDED',
                                         'hardware_lifecycle_status':'ready'}[name])
    proxy=Proxy()
    stale=SimpleNamespace(state='STANDBY',getDeviceProxy=lambda:proxy)
    assert DS_LaserPointing._fresh_point_optics_lifecycle(stale)['ready'] is True
    assert proxy.source is Source.CACHE


def test_native_readiness_error_cannot_fall_back_to_cached_on():
    class Source(Enum):
        CACHE=0
        DEV=1
    class Proxy:
        source=Source.CACHE
        def get_source(self):return self.source
        def set_source(self,value):self.source=value
        def state(self):raise RuntimeError('native state unavailable')
    proxy=Proxy()
    cached=SimpleNamespace(state='ON',hardware_connection_state='READY',
                           initialization_state='SUCCEEDED',getDeviceProxy=lambda:proxy)
    with pytest.raises(RuntimeError,match='native state unavailable'):
        DS_LaserPointing._fresh_point_optics_lifecycle(cached)
    assert proxy.source is Source.CACHE
