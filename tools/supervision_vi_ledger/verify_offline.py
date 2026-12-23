"""Exercise the XP bridge patches on private copies, never the installation."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BRIDGE = Path('C:/dev/SuperVision_VI_Bridge_20261124')
PYTHON = HERE.parent / 'xp_python34_extracted/python.exe'
INPUT_HASHES = {
    'supervision_vi_commands': '167f4e5a21befbcf75ca072002e9d47cda440dee32a5ede330177953f3fc2ff1',
    'supervision_vi_transport': '57378ed289fd5474ca1978daf5427b587531cea334fdb84f404b92191743afb6',
    'camera_stream': '1d6ccdd8b6305f03e7b1127ee681490957d595d2a1df9ae534cd058ec6941446',
}
MODULES = ('__init__', 'supervision_vi_runtime', 'supervision_vi_catalog',
           'supervision_vi_dispatch', 'command_protocol', 'runtime_identity',
           'acquisition_counter_timing', 'supervision_vi_worker', 'protocol',
           'errors', 'telemetry_relay', 'supervision_wire')
PATCHES = ('receipt_window.patch', 'runtime_efficiency.patch', 'transport_efficiency.patch')
CHECKS = ('check_ledger_window', 'check_runtime_efficiency', 'check_transport_efficiency')


def prepare(root, bridge):
    source = bridge / 'server/elyse_agent'
    package = root / 'elyse_agent'
    package.mkdir()
    for module in (*MODULES, *INPUT_HASHES):
        name = module + '.py'
        local = package / name
        shutil.copyfile(source / name, local)
        if module in INPUT_HASHES and hashlib.sha256(local.read_bytes()).hexdigest() != INPUT_HASHES[module]:
            raise RuntimeError('Unreviewed source revision: ' + name)
    shutil.copyfile(bridge / 'tests/test_vi_commands.py', root / 'test_vi_commands.py')
    for check in CHECKS:
        shutil.copyfile(HERE / (check + '.py'), root / (check + '.py'))
    for patch in PATCHES:
        # Windows checkouts can expand patch context to CRLF even when the
        # reviewed input files are LF. Leave the input files byte-exact.
        diff = (HERE / patch).read_bytes().replace(b'\r\n', b'\n')
        subprocess.run(['git', 'apply', '-'], input=diff, cwd=root, check=True)


def verify(bridge=BRIDGE, python=PYTHON):
    with tempfile.TemporaryDirectory(prefix='vi-ledger-offline-') as tmp:
        root = Path(tmp)
        prepare(root, bridge)
        subprocess.run([str(python), '-B', '-E', '-m', 'unittest', 'test_vi_commands', *CHECKS],
                       cwd=root, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bridge', type=Path, default=BRIDGE)
    parser.add_argument('--python34', type=Path, default=PYTHON)
    args = parser.parse_args()
    verify(args.bridge.resolve(), args.python34.resolve())
