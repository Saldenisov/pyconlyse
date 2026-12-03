"""Signed command channel to the fixed SuperVision host."""

import json

from DeviceServers.control.elyse_acq.control_client import ControlClient
from legacy.xp_acq_control.elyse_agent.supervision_vi_catalog import COMMANDS, validate_request
from legacy.xp_acq_control.elyse_agent.runtime_identity import valid_hex


HOST = '10.20.30.2'
ENDPOINT = 'http://' + HOST + ':8772/vi'
VARIANT = 'supervision_vi_command_bridge_v1'
NOT_ADMITTED = frozenset({
    'COMMAND_ADMISSION_BUSY_NOT_SUBMITTED', 'COMMAND_ADMISSION_EXPIRED_NOT_SUBMITTED',
    'VI_COMMAND_LEASE_EXPIRED_OR_CONTEXT_CHANGED', 'VI_COMMAND_IN_FLIGHT', 'VI_BINDING_NOT_CURRENT',
})


class SupervisionVICommandClient(ControlClient):
    def __init__(self, read_key, command_key):
        super().__init__(read_key, command_key, enabled=True, timeout=5.0)
        self.base = ENDPOINT

    def _read(self):
        runtime = self._exchange('/snapshot')
        control = runtime.get('control')
        if (runtime.get('server_variant') != VARIANT
                or runtime.get('host_role') != 'supervision'
                or runtime.get('command_backend') != 'LABVIEW_VI'
                or runtime.get('owner_mode') != 'LABVIEW_VI'
                or runtime.get('auto_initialize') is not False
                or runtime.get('remote_initialization_enabled') is not False
                or runtime.get('resource_count') != 0
                or not valid_hex(runtime.get('session_id'), 32)
                or not valid_hex(runtime.get('build_id'), 64)
                or type(runtime.get('state_revision')) is not int
                or not 0 <= runtime['state_revision'] <= 2**53-1
                or runtime.get('application_view_current') is not True
                or type(control) is not dict
                or control.get('schema_version') != 1
                or control.get('backend') != 'LABVIEW_VI'
                or control.get('session_id') != runtime['session_id']
                or control.get('state_revision') != runtime['state_revision']
                or type(control.get('enabled')) is not bool):
            raise ValueError('Current SuperVision LabVIEW command runtime required')
        capabilities = control.get('capabilities')
        if (type(capabilities) is not dict or not set(capabilities) <= set(COMMANDS)
                or any(type(entry) is not dict or type(entry.get('enabled')) is not bool
                       or not isinstance(entry.get('reason'), str) for entry in capabilities.values())):
            raise ValueError('Invalid LabVIEW capability contract')
        return runtime

    def submit(self, command, runtime):
        command = validate_request(command)
        def rejected(reason):
            return dict(command_id=command['command_id'], session_id=command['session_id'],
                        operation=command['operation'], error=reason, outcome='REJECTED',
                        hardware_acknowledged=False, dispatch_attempted=False)

        control = runtime['control']
        if not valid_hex(control.get('lease'), 32):
            # XP's cached view can advance between reading it and granting a
            # lease. Read again before dispatch, retaining the original intent.
            try:
                runtime = self.read()
            except (OSError, RuntimeError, ValueError):
                return rejected('SuperVision lease unavailable before dispatch')
            control = runtime['control']
        if (command['session_id'] != runtime['session_id']
                or command['expected_revision'] != runtime['state_revision']
                or control['enabled'] is not True
                or control['capabilities'].get(command['operation'], {}).get('enabled') is not True
                or not valid_hex(control.get('lease'), 32)):
            return rejected('SuperVision command changed before dispatch')
        body = json.dumps(dict(request=command, lease=control['lease']),
                          allow_nan=False, separators=(',', ':')).encode('utf-8')
        with self._transport_lock:
            try:
                result = self._exchange('/commands', body)
            except RuntimeError as error:
                if str(error) in NOT_ADMITTED:
                    return rejected(str(error))
                raise
        if (any(result.get(key) != command[key] for key in ('command_id', 'session_id', 'operation'))
                or result.get('hardware_acknowledged') is not False
                or result.get('outcome') not in ('DISPATCHED', 'REJECTED', 'UNKNOWN')):
            raise ValueError('SuperVision command receipt mismatch')
        if result['outcome'] == 'UNKNOWN':
            result['outcome'] = 'INDETERMINATE'
        result['error'] = result.get('error') or result.get('native_error') or ''
        return result
