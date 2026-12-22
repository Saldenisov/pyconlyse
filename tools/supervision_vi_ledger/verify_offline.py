"""Verify the single-file diff in a temporary directory, never in the installation."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BRIDGE = Path('C:/dev/SuperVision_VI_Bridge_20261124')
PYTHON = HERE.parent / 'xp_python34_extracted/python.exe'
SOURCE_HASH = '167f4e5a21befbcf75ca072002e9d47cda440dee32a5ede330177953f3fc2ff1'
MODULES = ('__init__', 'supervision_vi_commands', 'supervision_vi_runtime',
           'supervision_vi_catalog', 'supervision_vi_dispatch', 'command_protocol',
           'runtime_identity', 'acquisition_counter_timing')


def verify():
    source = BRIDGE / 'server/elyse_agent'
    if hashlib.sha256((source / 'supervision_vi_commands.py').read_bytes()).hexdigest() != SOURCE_HASH:
        raise RuntimeError('Unreviewed source revision')
    with tempfile.TemporaryDirectory(prefix='vi-ledger-offline-') as tmp:
        root = Path(tmp)
        package = root / 'elyse_agent'
        package.mkdir()
        for module in MODULES:
            shutil.copyfile(source / (module + '.py'), package / (module + '.py'))
        for script in (BRIDGE / 'tests/test_vi_commands.py', HERE / 'check_ledger_window.py'):
            shutil.copyfile(script, root / script.name)
        subprocess.run(['git', 'apply', str(HERE / 'receipt_window.patch')], cwd=root, check=True)
        subprocess.run([str(PYTHON), '-B', '-E', '-m', 'unittest', 'test_vi_commands',
                        'check_ledger_window'], cwd=root, check=True)


if __name__ == '__main__':
    verify()
