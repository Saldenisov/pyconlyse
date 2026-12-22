"""Install the pinned Windows LImA plugins into a separate, inactive conda prefix.

Run with the base conda Python in an x64 MSVC developer shell. The installed
Hamamatsu DCAM runtime supplies dcamapi.dll, not a second local SDK copy.
"""

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

PACKAGES = {
    "lima-camera-hamamatsu-1.11.0-py313h659f713_0.conda": (
        "ebdf01c61f866c480281174dae212a4d6bc881faefc1c8472cfd166706a51cec"
    ),
    "lima-camera-simulator-1.12.1-py313h659f713_2.conda": (
        "c3e22a47fbf5617ce496362640cd3a63890c0de9427f8ae4772f4aad1234f4a3"
    ),
}


def install(prefix, work, cache):
    from conda_package_handling import api

    if not (prefix / "conda-meta/lima-core-1.11.3-py313h659f713_0.json").exists():
        raise RuntimeError("Expected the pinned Windows Python 3.13 LImA environment")
    target = prefix / "Library/bin/vd2_lima_properties.dll"
    if target.exists():
        raise RuntimeError(f"Existing installation at {target}. Use a fresh prefix.")
    compiler = shutil.which("cl.exe")
    if compiler is None:
        raise RuntimeError("Use an x64 Visual Studio developer shell")
    files = []
    for package, digest in PACKAGES.items():
        archive = (cache or work) / package
        if not cache:
            url = "https://conda.anaconda.org/esrf-bcu/win-64/" + package
            with urllib.request.urlopen(url, timeout=60) as response:
                archive.write_bytes(response.read())
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"SHA256 mismatch for {package}")
        folder = work / package.split("-")[2]
        api.extract(str(archive), dest_dir=str(folder))
        for line in (folder / "info/files").read_text().splitlines():
            path = Path(line)
            if line.startswith(("Lib/site-packages/lima/", "Library/bin/")) and (
                path.suffix in {".dll", ".pyd", ".py"}
            ):
                if (prefix / path).exists():
                    raise RuntimeError(f"Refusing to overwrite {prefix / path}")
                files.append((folder / path, prefix / path))
    source = Path(__file__).resolve().with_name("lima_properties.cpp")
    library = work / "hamamatsu/Library/lib/liblimahamamatsu.lib"
    subprocess.run(
        [
            compiler, "/nologo", "/std:c++17", "/EHsc", "/MD", "/O2", "/LD",
            str(source), str(library), "/link", "/OUT:" + target.name,
        ],
        cwd=work, check=True,
    )
    for src, dst in [*files, (work / target.name, target)]:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path)
    parser.add_argument("--cache", type=Path, help="Local directory of pinned archives")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as staging:
        install(args.prefix.resolve(), Path(staging), args.cache)
