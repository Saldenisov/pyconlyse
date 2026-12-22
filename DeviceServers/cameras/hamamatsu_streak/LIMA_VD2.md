# VD2 LImA dark readout on Everest

| Item | Value |
|---|---|
| Tango server | `DS_HAMAMATSU_LIMA/standalone` |
| Device | `vd2/camera/lima` |
| Existing VD2 endpoint | `vd2/camera/dcam`, unchanged |
| Existing spectrograph | `manip/CR/ANDOR_KYMERA1`, KY-3804 |
| Readout | C13440-20CU, 303256, LImA Hamamatsu 1.11.0 |
| Streak head | C13410, existing USB control and VRT rearm |
| Timing | DG645, 001771, through `manip/sync/DG645` |

The LImA process starts with its camera closed. The VD2 web application and coordinator offer an explicit choice of readout server before preparation. The coordinator defaults to DCAM at startup and after a successful Unprepare.

## Operating decision, 14 December 2026

Use the existing Tango DCAM server for routine VD2 measurements. Keep LImA available for dark checkout. The operator will choose when to qualify LImA with light during a real experiment. The deployed LImA server currently requires both shutters closed and MCP gain at zero.

The dark checkout delivered 61 consecutive 640 × 508 frames to the web API in 12 s at 4.9997 Hz from the internal DG645 clock. The internal browser showed 5.0 Hz for acquisition and display. Illuminated measurements and long-duration stability remain unverified.

## Restart after a reboot

From the Everest checkout, first check whether the device already answers. If it is running, leave it running. To start a stopped instance in PowerShell, use

```powershell
Set-Location C:\dev\pyconlyse
$python = "$env:USERPROFILE\miniconda3\envs\vd2-lima313\python.exe"
& $python -B -u -m DeviceServers.cameras.hamamatsu_streak.DS_HAMAMATSU_LIMA standalone
```

The installed instance uses `TANGO_HOST=10.20.30.202:10000`. Confirm `ReadoutBackend = LImA/hamamatsu`, `State = OFF` and `AcquisitionActive = false` on startup. Registration is already complete. On a replacement database, use `python -m DeviceServers.cameras.hamamatsu_streak.register_lima` only after checking the target database and backup device. Existing mismatched properties cause an error.

## Operating scope

- The sensor and Kymera have separate native owners. Kymera stays on its existing Tango server. The LImA server locks the backup DCAM endpoint and verifies that it is idle before opening the camera. Do not start HPD-TA or RemoteEx in parallel.
- Use the facility's dark checkout procedure. Verify both shutters closed, MCP gain zero, the correct optical path, and the flash lamp supply at 0 V before enabling pulses. The camera server cannot measure lamp voltage. Keep the hardware controls under operator supervision.
- `OpenReadout` verifies the detector identity. `SetROI([352,1632,516,1532,2])` selects 640 × 508 binned pixels. `StartLive` uses sensor-internal timing for Focus. `StartSynchronizedLiveWithClosedShutterAt` uses a calibrated time range and a pulse per frame. The internal DG645 clock drives the setup externally to the detector. The C13410 is rearmed after each received frame.
- `ReadPreviewFrame` provides the latest frame. `BufferSequence` and `ReadSequenceFrame` provide ordered data. Decode `vd2-frame-v1` as two little-endian 64-bit signed integers followed by little-endian uint16 pixels. The two integers are acquisition-relative LImA microseconds and a zero-based frame number. They are unsuitable as absolute exposure timestamps. Preview adds two little-endian unsigned 16-bit integers for width and height after the first two fields.
- The new endpoint restricts synchronized operation to closed-shutter, zero-gain, normal-gate single sweeps. It rejects open-shutter sweeps and software-triggered sweeps. This release has no illuminated or paired optical qualification.

## Release and fallback

Stop the clock and verify that frame count stops increasing. Use `StopLive` and `CloseReadout` on LImA. Confirm `OFF`, `AcquisitionActive=false`, and the backup endpoint unlocked. Park the head and verify Focus, shutter closed and MCP zero. Follow the normal facility procedure for releasing Kymera and power. Preserve the VD2 voltage confirmation. If release is uncertain, retain power and inspect the server status.

The coordinator returns to `vd2/camera/dcam` after a successful VD2 Unprepare. To retire the test process, stop only `DS_HAMAMATSU_LIMA/standalone` after verifying release.

## Reproducible environment

The tested Windows x64 environment used Python 3.13.18, PyTango 10.3.3, LImA core 1.11.3, simulator 1.12.1 and the installed DCAM runtime. The C++ bridge links to the plugin's exported property methods and borrows the SIP camera pointer. It depends on this plugin ABI and the MSVC dynamic runtime. Rebuild and requalify it before changing the plugin or compiler ABI.

Use a fresh prefix on a host with DCAM already installed. In an x64 Visual Studio developer PowerShell, from the checkout root, run

```powershell
$prefix = "$env:USERPROFILE\miniconda3\envs\vd2-lima313-check"
$base = "$env:USERPROFILE\miniconda3"
& "$base\Scripts\conda.exe" create --prefix $prefix --override-channels -c esrf-bcu -c conda-forge python=3.13 lima-core=1.11.3=py313h659f713_0 lima-sip6=13.10.0 numpy=2.5.5 pip
& "$prefix\python.exe" -m pip install --only-binary=:all: pytango==10.3.3 psutil==7.2.2 pytest==8.4.2
& "$base\python.exe" -B DeviceServers\cameras\hamamatsu_streak\install_lima_plugins.py $prefix
& "$prefix\python.exe" -B -m pytest -q -o addopts= --confcutdir=tests/integration tests/integration/tango/test_lima_streak.py
```

The installer checks archive hashes and uses the system DCAM DLL. It needs `conda-package-handling` in the base environment. The loopback test uses a file database and the LImA simulator. No physical commands are sent. The LImA class inherits the VD2 protocol and worker in the current checkout's `DS_HAMAMATSU_DCAM.py`. Preserve the matching `live_display.py`, `c13410_usb.py`, timing module and VD2 configuration when packaging this checkout.
