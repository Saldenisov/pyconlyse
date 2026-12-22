"""Build the VD2 Uno Ethernet image locally. No upload or serial access."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adc-threshold", type=int, metavar="ADC",
                        help="Qualified A0 high threshold. Omit for diagnostics with ARM disabled.")
    parser.add_argument("--ignition-pulse-ms", type=int, metavar="MS",
                        help="Qualified pulse for the isolated D8 ignition driver. Omit to keep D8 unused.")
    parser.add_argument("--three-attempts", action="store_true",
                        help="Up to three 50 ms pulses, separated by at least 200 ms, on explicit IGNITE.")
    args = parser.parse_args()
    if args.three_attempts and args.ignition_pulse_ms != 50:
        parser.error("--three-attempts requires --ignition-pulse-ms 50")
    if args.adc_threshold is not None and not 0 < args.adc_threshold < 1023:
        parser.error("Use a qualified ADC threshold excluding both rails.")
    if args.ignition_pulse_ms is not None and (
            args.adc_threshold is None or not 1 <= args.ignition_pulse_ms <= 2000):
        parser.error("Ignition requires a qualified A0 threshold and a qualified pulse of 1–2000 ms.")
    local = Path(os.environ["LOCALAPPDATA"])
    base = local / "Arduino15"
    avr = base / "packages/arduino/hardware/avr/1.8.7"
    tools = base / "packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7/bin"
    core = avr / "cores/arduino"
    spi = avr / "libraries/SPI/src"
    ethernet = base / "libraries/Ethernet/src"
    sketch = Path(__file__).parent / "Vd2LampGate/Vd2LampGate.ino"
    key = (local / "Pyconlyse/vd2-lamp-gate.key").read_text(encoding="ascii").strip()
    if len(key)!=32 or not all(c in "0123456789abcdef" for c in key):
        raise ValueError("Invalid local Ethernet key")
    tag = f"threshold-{args.adc_threshold}" if args.adc_threshold is not None else "monitor"
    if args.ignition_pulse_ms is not None:
        tag += f"-ignition-{args.ignition_pulse_ms}ms"
    if args.three_attempts:
        tag += "-3x-gap200ms"
    build = Path(tempfile.mkdtemp(prefix=f"vd2-a0-{tag}-", dir=local / "Pyconlyse"))
    print(build, flush=True)

    def call(tool, *params):
        subprocess.run([tools / ("avr-"+tool+".exe"), *params], cwd=build, check=True)

    options = ["-mmcu=atmega328p", "-Os", "-flto", "-DF_CPU=16000000UL", "-DARDUINO=10819",
               "-DARDUINO_AVR_UNO", "-DARDUINO_ARCH_AVR", "-ffunction-sections", "-fdata-sections"]
    includes = ["-I"+str(p) for p in (build,core,avr/"variants/standard",spi,ethernet,sketch.resolve().parent)]
    cpp = ["-std=gnu++11", "-fno-exceptions", "-fno-threadsafe-statics", "-fpermissive"]
    flags = ["-DVD2_ENABLE_ETHERNET", "-DVD2_RELAY_ACTIVE=LOW", "-DVD2_SIMMER_A0"]
    if args.adc_threshold is not None:
        flags.append(f"-DVD2_A0_THRESHOLD_ADC={args.adc_threshold}")
    if args.ignition_pulse_ms is not None:
        flags.append(f"-DVD2_SIMMER_IGNITION_PULSE_MS={args.ignition_pulse_ms}")
    if args.three_attempts:
        flags.append("-DVD2_SIMMER_THREE_ATTEMPTS")
    header = build / "vd2_lamp_key.h"
    try:
        header.write_text('#define VD2_ETHERNET_KEY "'+key+'"\n', encoding="ascii")
        call("g++", *options, *cpp, *flags, *includes, "-c", "-x", "c++", sketch.resolve(), "-o", "gate.o")
    finally:
        header.unlink(missing_ok=True)
    objects = []
    for i,source in enumerate(sorted(core.iterdir())):
        if source.suffix not in (".c", ".cpp", ".S"):
            continue
        obj = f"core-{i}.o"
        if source.suffix == ".cpp":
            call("g++", *options, *cpp, *includes, "-c", source, "-o", obj)
        else:
            call("gcc", *options, *includes, "-c", source, "-o", obj)
        objects.append(obj)
    call("gcc-ar", "rcs", "core.a", *objects)
    network = []
    for i,source in enumerate([spi/"SPI.cpp", *sorted(ethernet.rglob("*.cpp"))]):
        obj = f"net-{i}.o"
        call("g++", *options, *cpp, *includes, "-c", source, "-o", obj)
        network.append(obj)
    name = "VD2-A0-"+tag
    call("gcc", "-Os", "-flto", "-fuse-linker-plugin", "-Wl,--gc-sections", "-mmcu=atmega328p",
         "-o", name+".elf", "gate.o", *network, "core.a", "-lm")
    call("objcopy", "-O", "ihex", "-R", ".eeprom", name+".elf", name+".hex")
    call("size", "-C", "--mcu=atmega328p", name+".elf")


if __name__ == "__main__":
    main()
