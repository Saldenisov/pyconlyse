"""Verify the modular Acquisition telemetry patch on a private XP package copy."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ACQUISITION = Path("C:/dev/pyconlyse/.tmp/acq-isolated-xp-20261022-v8")
PYTHON = HERE.parent / "xp_python34_extracted/python.exe"
INPUT_HASHES = {
    "elyse_agent/standard_banks.py": "07d18a4c68a9842a4be4ab45d8c170810c7c54e428c237ebc1fd86d9c0a5a953",
    "elyse_agent/dual_mode_telemetry.py": "aa2a6bbe6908d88393131091d6aaacfe7a4cda90d80c7a63dcc3d0ae803008b6",
    "elyse_agent/telemetry_publisher.py": "a8e671c04b8c747918ca32f3f91c032179d44816c25c1fd944f943a7aeb05d82",
    "data/standard_telemetry_schema.json": "a4409550873e5bbb22b9fb15e2e9c8801ae0a4bc181ea11d43003222cb85aecd",
}
MODULES = ("__init__", "errors", "protocol", "supervision_wire", "telemetry_relay",
           "telemetry_view", "labview_telemetry", "shared_state", "shared_state_receiver")


def prepare(root, acquisition):
    (root / "elyse_agent").mkdir()
    (root / "data").mkdir()
    for name, digest in INPUT_HASHES.items():
        raw = (acquisition / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise RuntimeError("Unreviewed source revision: " + name)
        # Compare original bytes before normalizing the disposable patch inputs.
        (root / name).write_bytes(raw.replace(b"\r\n", b"\n") if name.endswith(".py") else raw)
    for module in MODULES:
        name = "elyse_agent/" + module + ".py"
        shutil.copyfile(acquisition / name, root / name)
    shutil.copyfile(HERE / "check_telemetry.py", root / "check_telemetry.py")
    diff = (HERE / "telemetry.patch").read_bytes().replace(b"\r\n", b"\n")
    subprocess.run(["git", "apply", "-"], input=diff, cwd=root, check=True)


def verify(acquisition=ACQUISITION, python=PYTHON):
    with tempfile.TemporaryDirectory(prefix="acq-telemetry-offline-") as tmp:
        root = Path(tmp)
        prepare(root, acquisition)
        subprocess.run([str(python), "-B", "-E", "-m", "unittest", "check_telemetry"],
                       cwd=root, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquisition", type=Path, default=ACQUISITION)
    parser.add_argument("--python34", type=Path, default=PYTHON)
    args = parser.parse_args()
    verify(args.acquisition.resolve(), args.python34.resolve())
