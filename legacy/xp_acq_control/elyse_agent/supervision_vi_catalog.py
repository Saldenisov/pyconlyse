"""Server-side mapping of named commands to existing SuperVision UI events.

The native adapter contains no operation names. Adding another existing UI
event here does not require rebuilding that adapter.
"""
from collections import OrderedDict
import math

from .command_protocol import validate_request as validate_native_request

COMMANDS = OrderedDict()


def command(operation, control, field, path, group, kind='boolean', mode='press',
            value=True, basic=True, minimum=None, maximum=None):
    COMMANDS[operation] = dict(control=control, field=field, path=path, group=group,
        kind=kind, mode=mode, value=value, basic=basic, minimum=minimum, maximum=maximum,
        requires_idle=control in ('Page Modulateur','Page Fluides','Page HT','Page HF','Page Alimentations')
            and not field.startswith(('<','>')))


for operation, field, index in (
    ('modulator.general.start', 'Marche MOD', 22), ('modulator.general.stop', 'Arrêt MOD', 23),
    ('chauffage.start', 'Marche CHAUFFAGE MOD', 46), ('chauffage.stop', 'Arrêt CHAUFFAGE MOD', 47),
    ('prema.start', 'Marche PREMA MOD', 48), ('prema.stop', 'Arrêt PREMA MOD', 49),
    ('focales.start', 'Marche FOCALES MOD', 52), ('focales.stop', 'Arrêt FOCALES MOD', 53),
    ('relays_ht.start', 'Marche RELAIS HT MOD', 50), ('relays_ht.stop', 'Arrêt RELAIS HT MOD', 51),
    ('modulator.reset', 'Reset MOD', 21)):
    command(operation, 'Page Modulateur', field, [index], 'Modulateur')
for operation, field, index in (
    ('cooling.start', 'Marche régulation', 9), ('cooling.stop', 'Arrêt régulation', 8),
    ('cooling.canon.decrease', '< Canon', 7), ('cooling.canon.increase', '> Canon', 6),
    ('cooling.section.decrease', '< Section', 20), ('cooling.section.increase', '> Section', 19)):
    command(operation, 'Page Fluides', field, [index], 'Refroidissement')
for operation, field, index in (
    ('alimentation_ht.start', 'Marche HT', 10), ('alimentation_ht.stop', 'Arrêt HT', 11),
    ('alimentation_ht.reset', 'Reset HT', 9), ('modulator_impulse.start', 'Marche pulse MOD', 25),
    ('modulator_impulse.stop', 'Arrêt pulse MOD', 24)):
    command(operation, 'Page HT', field, [index], 'HT')
for family, names, indices in (
    ('ht_voltage', ('<< HT', '< HT', '> HT', '>> HT'), (15, 13, 14, 16)),
    ('preamplifier', ('<< Préampli', '< Préampli', '> Préampli', '>> Préampli'), (21, 19, 20, 22)),
    ('hf.attenuator', ('<< Att HF', '< Att HF', '> Att HF', '>> Att HF'), (2, 4, 3, 1)),
    ('hf.phase', ('<< déphaseur HF', '< déphaseur HF', '> déphaseur HF', '>> déphaseur HF'), (14, 16, 15, 13))):
    root = 'Page HF' if family.startswith('hf.') else 'Page HT'
    for action, field, index in zip(('decrease_large', 'decrease', 'increase', 'increase_large'), names, indices):
        command(family+'.'+action, root, field, [index], 'HF' if root == 'Page HF' else 'HT')
command('hf.start', 'Page HF', 'Marche att./déph.', [7], 'HF')
command('hf.stop', 'Page HF', 'Arrêt att./déph.', [6], 'HF')
for operation, field, index in (
    ('magnets.power.start', 'Marche Aimants.', 4), ('magnets.power.stop', 'Arrêt Aimants', 3),
    ('magnets.zero', 'Aimant 0V', 12)):
    command(operation, 'Page Alimentations', field, [index], 'Alimentations aimants')

DIRECT = ('Dipôle 1', 'Focale', 'Phase HF / Laser', 'Correcteur H1', 'Correcteur V1',
          'Correcteur H2', 'Correcteur V2', 'Triplet 1-1', 'Triplet 1-2', 'Correcteur H3', 'Correcteur V3')
DEVIATED = ('Quadrupôle 1', 'Quadrupôle 2', 'Triplet 2-1', 'Triplet 2-2',
            'Correcteur H4', 'Correcteur V4', 'Dipôle 2', 'Correcteur H5', 'Correcteur V5')
for line, root, labels in (('direct', 'Voie directe', DIRECT), ('deviated', 'Voie déviée', DEVIATED)):
    for index, label in enumerate(labels):
        for action, field, subindex, mode in (
            ('toggle', 'M/A', 0, 'toggle'), ('range', 'X1/X10', 4, 'toggle'),
            ('decrease_large', '<<', 7, 'press'), ('decrease', '<', 8, 'press'),
            ('increase', '>', 9, 'press'), ('increase_large', '>>', 10, 'press')):
            command('magnets.{}.{}.{}'.format(line, index, action), root, label+' / '+field,
                    [index, subindex], root, mode=mode)

for station in (1, 2, 3):
    command('faraday_{}.en_pulse'.format(station), 'Position Faraday '+str(station), 'EN / HORS', [],
            'Faraday', mode='press')
for action, value in (('en', 0), ('hors', 1)):
    command('laser_mirror.'+action+'_pulse', 'Position Miroir Laser', 'Miroir '+action.upper(), [],
            'Diagnostics', kind='integer', mode='fixed', value=value)
for action, value in (('stop', 0), ('start', 1)):
    command('slits.power.'+action, 'Fentes', 'Alimentation fentes '+action, [],
            'Diagnostics', kind='integer', mode='fixed', value=value)
for station in (1, 2, 3):
    command('diagnostics.T{}.set'.format(station), 'Position diagnostique T'+str(station),
            'Position T'+str(station), [], 'Diagnostics', kind='integer', mode='set',
            minimum=0, maximum=65535, basic=False)
for action, value in (('stop', 0), ('laser', 1), ('T1', 2), ('T2', 3), ('T3', 4)):
    command('translators.'+action, 'Translateurs', action, [], 'Translateurs',
            kind='integer', mode='fixed', value=value, basic=False)
for operation, root in (
    ('motion.initialize', 'Initialisation'), ('motion.forward_x', 'Move forward X'),
    ('motion.forward_y', 'Move forward Y'), ('motion.reverse_x', 'Move reverse X'),
    ('motion.reverse_y', 'Move reverse Y'), ('motion.autotune', 'autotune'),
    ('files.load', 'LOAD'), ('files.validate_load', 'VALIDER LOAD'), ('camera.save', 'Save img0')):
    command(operation, root, root, [], 'Interface locale', basic=False)
for index, field in enumerate(('zoom 0,5', 'zoom x1', 'zoom x2', 'zoom x3', '250', 'Clear 250')):
    command('camera.tool.'+str(index), 'Outils vidéo', field, [index], 'Vidéo', basic=False)
for operation, root, maximum in (
    ('camera.channel.set', 'Voies NI1409', 3), ('camera.average.set', 'Moyenne CxCy', 65535),
    ('camera.density.set', 'Densité optique', 65535)):
    command(operation, root, root, [], 'Vidéo', kind='integer', mode='set',
            minimum=0, maximum=maximum, basic=False)
for index in range(32):
    command('synchronization.{}.set'.format(index), 'Page Synchronisation', 'Champ '+str(index+1),
            [index], 'Synchronisation', kind='number', mode='set', basic=False)

BASIC = tuple(name for name, spec in COMMANDS.items() if spec['basic'])
BUTTONS = OrderedDict((name, (spec['control'], spec['field'])) for name, spec in COMMANDS.items())


def validate_request(value):
    if type(value) is not dict:
        raise ValueError('Exact named VI command required')
    operation = value.get('operation')
    if operation not in COMMANDS:
        raise ValueError('Unknown SuperVision VI command')
    # Reuse exact identity, envelope and confirmation validation.
    validate_native_request(dict(value, operation='modulator.general.start', value=None))
    spec, setting = COMMANDS[operation], value['value']
    if spec['mode'] != 'set':
        if setting is not None:
            raise ValueError('This named button takes no setpoint')
    elif spec['kind'] == 'boolean':
        if type(setting) is not bool:
            raise ValueError('Exact Boolean required')
    elif spec['kind'] in ('integer', 'number'):
        types = (int,) if spec['kind'] == 'integer' else (int, float)
        if type(setting) not in types or not math.isfinite(setting):
            raise ValueError('Finite {} required'.format(spec['kind']))
        if spec['minimum'] is not None and setting < spec['minimum']:
            raise ValueError('Value below the named UI range')
        if spec['maximum'] is not None and setting > spec['maximum']:
            raise ValueError('Value above the named UI range')
    else:
        if type(setting) is not str or len(setting) > 512:
            raise ValueError('Bounded UI string required')
    return dict(value)
