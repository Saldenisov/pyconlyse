"""Loopback-only ELYSE command and telemetry fixture for browser testing."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import RLock

from flask import Flask, abort, jsonify, make_response, request, send_from_directory
from flask_jwt_extended import JWTManager, create_access_token, set_access_cookies
from flask_socketio import SocketIO

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / 'web' / 'frontend'
sys.path[:0] = [str(ROOT), str(ROOT / 'web' / 'backend')]

from legacy.xp_acq_control.elyse_agent.supervision_vi_catalog import COMMANDS
import acq_control_api as api

PORT = 5088
ORIGIN = 'http://127.0.0.1:{}'.format(PORT)
ITEST = 'elyse/pdu/itest'
STAGES = {name: index for name, index in zip(
    ('modulator.general', 'cooling', 'chauffage', 'prema', 'relays_ht', 'focales',
     'alimentation_ht', 'modulator_impulse', 'magnets.power'),
    (8, 3, 14, 20, 26, 32, 38, 44, 58))}
ARROWS = {'decrease_large': -10, 'decrease': -1, 'increase': 1, 'increase_large': 10}
SETPOINTS = {
    'cooling.canon': ('C8NI6703', 1, .1), 'cooling.section': ('C8NI6703', 2, .1),
    'ht_voltage': ('C9NI6703', 0, .1), 'preamplifier': ('C8NI6703', 6, 1),
    'hf.phase': ('C8NI6703', 3, 1), 'hf.attenuator': ('C8NI6703', 4, 1),
}
SLOTS = (1, 3, 5, 6, 7, 9, 11, 12)


class Demo:
    def __init__(self):
        self.lock = RLock()
        self.session = secrets.token_hex(16)
        self.revision = 0
        self.results = {}
        self.enabled_outputs = {}
        self.large_step = {}
        wiring = json.loads((FRONTEND / 'src' / 'elyseSupervisionWorkspace.json').read_text(encoding='utf-8'))
        self.magnets = {f'magnets.{line}.{row["index"]}': row for line, spec in wiring['lines'].items() for row in spec['rows']}
        self.banks = {bank: [0.0] * size for bank, size in (
            ('C1NI6071E', 64), ('C2NI6071E', 64), ('C6NI6703', 10), ('C7NI6703', 10),
            ('C8NI6703', 10), ('C9NI6703', 10), ('VAM-A', 64), ('C1011NI6602', 33))}
        self.banks.update(C3_IN_DIO96=[False] * 56, C4_IN_DIO96=[False] * 64, EPS=[False] * 77, DPS=[False] * 29)
        self.banks['C8NI6703'][1:3] = [21.0, 27.9]
        self.banks['C8NI6703'][6] = 360.0
        self.banks['C9NI6703'][0] = 6.5
        self.currents = dict.fromkeys(SLOTS, 0.0)
        self.outputs = dict.fromkeys(SLOTS, 0)

    def read(self):
        with self.lock:
            return dict(session_id=self.session, state_revision=self.revision, build_id='d' * 64, state='SIMULATION',
                        control=dict(enabled=True, lease=secrets.token_hex(16), results=list(self.results.values()),
                                     capabilities={name: dict(enabled=True, reason='', configured=True) for name in COMMANDS}))

    def submit(self, command, runtime):
        with self.lock:
            if command['expected_revision'] != self.revision or command['session_id'] != self.session:
                return dict(command_id=command['command_id'], session_id=self.session, operation=command['operation'],
                            outcome='REJECTED', dispatch_attempted=False, error='DEMO_REVISION_CHANGED', hardware_acknowledged=False)
            operation = command['operation']
            self.apply(operation)
            self.revision += 1
            receipt = dict(command_id=command['command_id'], session_id=self.session, operation=operation,
                           outcome='DISPATCHED', hardware_acknowledged=False, simulated=True)
            self.results[command['command_id']] = receipt
            return receipt

    def apply(self, operation):
        target, action = operation.rsplit('.', 1)
        if target in STAGES and action in ('start', 'stop'):
            self.banks['EPS'][STAGES[target]] = action == 'start'
            if target == 'cooling':
                for index in (0, 1, 4, 6, 7, 10):
                    self.banks['C3_IN_DIO96'][index] = action == 'start'
            return
        if target in SETPOINTS:
            bank, index, step = SETPOINTS[target]
            self.banks[bank][index] = round(self.banks[bank][index] + ARROWS[action] * step, 3)
            return
        if target in self.magnets:
            if action == 'toggle':
                self.enabled_outputs[target] = not self.enabled_outputs.get(target, False)
            elif action == 'range':
                self.large_step[target] = not self.large_step.get(target, False)
            else:
                row = self.magnets[target]
                binding = row['consigne']
                control = next(b for b in row['native_buttons'] if b['label'] == {
                    'decrease_large': '<<', 'decrease': '<', 'increase': '>', 'increase_large': '>>'}[action])
                step = control.get('step_choices', [.01 * abs(ARROWS[action]), .1 * abs(ARROWS[action])])
                delta = step[int(self.large_step.get(target, False))] * (1 if ARROWS[action] > 0 else -1)
                data = self.banks[binding['bank']]
                data[binding['index']] = round(data[binding['index']] + delta, 6)

    def telemetry(self):
        with self.lock:
            publications = {}
            for bank, data in self.banks.items():
                schema = dict(type='Cluster', name='C10-11 NI6602' if bank == 'C1011NI6602' else bank,
                              fields=[dict(type='Boolean' if type(value) is bool else 'DBL') for value in data])
                publications[bank] = dict(sequence=self.revision, age_seconds=0, stale=False, data=list(data),
                                          error=dict(status=False, code=0), lv_type=schema)
            return dict(schema_version=1, execution_allowed=False, quality='FRESH', source='SIMULATION',
                        server_state='ON', expected_banks=list(publications), stale_after_seconds=2,
                        observed_utc=datetime.now(timezone.utc).isoformat(), snapshot=dict(publications=publications,
                            receiver_session=self.session, received_this_process=self.revision), error_banks=[],
                        stale_banks=[], unavailable_banks=[], orchestrators={})

    def itest(self):
        with self.lock:
            return dict(success=True, ids=list(SLOTS), names=[f'iTest démo {i}' for i in SLOTS],
                        states=list(self.outputs.values()), currents_setpoint=list(self.currents.values()),
                        currents_meas=[self.currents[i] if self.outputs[i] else 0.0 for i in SLOTS],
                        current_limits=[-5, 15] * len(SLOTS))


def serve(build, state):
    os.environ.update(PYCONLYSE_PRODUCTION='false', PYCONLYSE_ENFORCE_DEVICE_AUTH='false')
    demo = Demo()
    api.SupervisionVICommandClient = lambda *keys: demo
    api.SUPERVISION_COOKIE = 'supervision_demo_control'
    app = Flask(__name__, static_folder=None)
    socket = SocketIO(app, async_mode='threading')
    read, command, local = (state / name for name in ('read', 'command', 'local'))
    for key in (read, command, local):
        key.write_bytes(secrets.token_hex(32).encode('ascii'))
    app.config.update(ELYSE_COMMAND_BACKEND='LABVIEW_VI', ELYSE_SUPERVISION_VI_READ_KEY_FILE=str(read),
                      ELYSE_SUPERVISION_VI_COMMAND_KEY_FILE=str(command),
                      ELYSE_CONTROL_STATE_DB=str(state / 'commands.sqlite3'), ACQ_LOCAL_CONSOLE_ENABLED=True,
                      ACQ_LOCAL_CONSOLE_ORIGIN=ORIGIN, ACQ_LOCAL_CONSOLE_KEY_FILE=str(local),
                      ACQ_LOCAL_CONSOLE_DB_FILE=str(state / 'approvals.sqlite3'),
                      JWT_SECRET_KEY=secrets.token_hex(32), JWT_TOKEN_LOCATION=['cookies'],
                      JWT_COOKIE_CSRF_PROTECT=False)
    JWTManager(app)
    app.register_blueprint(api.api)
    app.add_url_rule('/api/elyse/acquisition/telemetry', endpoint='demo_telemetry', view_func=lambda: jsonify(demo.telemetry()))
    app.add_url_rule('/api/elyse/supervision', endpoint='demo_supervision',
                     view_func=lambda: jsonify(schema_version=1, execution_allowed=False, dps_fields=[]))

    @app.get('/api/device/ds_itest_psu/' + ITEST + '/tab_config')
    def itest_config():
        groups = {'ALL': SLOTS, 'V0': (1, 3, 5, 6, 11), 'VD2': SLOTS}
        return jsonify(success=True, tab_configs={tab: dict(enabled=True, slots=slots, defaults={})
                                                  for tab, slots in groups.items()})

    @app.get('/api/device/itest/' + ITEST + '/all_slots')
    def itest_read():
        return jsonify(demo.itest())

    @app.post('/api/device/itest/' + ITEST + '/slot/<int:slot>/<field>')
    def itest_write(slot, field):
        if not api._local_subject():
            abort(403)
        if slot not in SLOTS:
            abort(404)
        body = request.get_json()
        with demo.lock:
            if field == 'current' and type(body.get('value')) in (int, float) and -5 <= body['value'] <= 15:
                demo.currents[slot] = body['value']
            elif field == 'output' and type(body.get('state')) is int and body['state'] in (0, 1):
                demo.outputs[slot] = body['state']
            else:
                abort(400)
            return jsonify(success=True, slot_id=slot, current_setpoint=demo.currents[slot])

    @socket.on('subscribe_device')
    def subscribe(data):
        if data.get('device') == ITEST:
            socket.emit('subscribed', {'device': ITEST}, to=request.sid)

    @app.get('/demo/results')
    def results():
        with demo.lock:
            return jsonify(commands=list(demo.results.values()), itest=demo.itest(), stages={
                name: demo.banks['EPS'][index] for name, index in STAGES.items()})

    @app.get('/')
    @app.get('/elyse')
    def index():
        page = (build / 'index.html').read_text(encoding='utf-8')
        label = '<div style="background:#693b0c;color:white;padding:.35rem" role="status">DÉMONSTRATION · SIMULATION</div>'
        response = make_response(page.replace('<div id="root">', label + '<div id="root">'))
        if api.browser_session() is None:
            set_access_cookies(response, create_access_token(identity='saldenisov'))
        return response

    @app.get('/<path:asset>')
    def static(asset):
        return send_from_directory(build, asset)

    socket.run(app, host='127.0.0.1', port=PORT, use_reloader=False, allow_unsafe_werkzeug=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--build', type=Path, required=True)
    opts = cli.parse_args()
    if not (opts.build / 'index.html').is_file():
        cli.error('Select a compiled Pyconlyse frontend.')
    with tempfile.TemporaryDirectory(prefix='elyse-supervision-demo-') as state:
        serve(opts.build.resolve(), Path(state))
