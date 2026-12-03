# Andor PyLabLib Stack

## Newton / SR303i over camera I2C (2026-11-19)

The Everest Newton `7428` and SR303i `SR0278` communicate through the
Newton camera's I2C port. SOLIS was verified to read the actual spectrograph
EEPROM and acquire a CCD frame. No EEPROM values were written.

The installed 64-bit `atshamrock.dll` dynamically requests the module name
`atmcd32d.dll`, even though the camera SDK is distributed as `atmcd64d.dll`.
Loading the latter under its normal name initialized Newton but enumerated
zero spectrographs. A matching 64-bit camera DLL loaded under the legacy
module name enumerated `SR0278` and read `540.93 nm`.

`i2c_shamrock.py` stages matching installed SDK DLLs in a content-addressed
`%LOCALAPPDATA%\pyconlyse\andor-i2c` directory. It preserves vendor files,
checks 64-bit PE architecture, and rejects a changed staged library.
The CCD process owns both native SDKs. The separate spectrograph Tango
server forwards a restricted JSON command through `I2CSpectrograph`;
it does not load a camera DLL. Serial identity and reconnect session are
verified. Raw I2C, EEPROM and camera power operations are not exposed.
Optical changes require stopped camera acquisition. Closing/restarting the
spectrograph facade retains the native SDK and CCD cooling; verified warm
camera release closes the native spectrograph before the camera SDK.

Everest device properties:

| Device | Property | Value |
| --- | --- | --- |
| `manip/CR/ANDOR_CCD1` | `dll_path`, `ini_path` | `C:\Program Files\Andor SDK` |
| `manip/CR/ANDOR_CCD1` | `shamrock_dll_path` | `C:\Program Files\Andor SDK\Shamrock64` |
| `manip/CR/ANDOR_CCD1` | `i2c_shamrock_serial` | `SR0278` |
| `manip/CR/ANDOR_SHAMROCK1` | `i2c_camera_ds` | `manip/CR/ANDOR_CCD1` |
| `manip/CR/ANDOR_SHAMROCK1` | `spectrograph_serial` | `SR0278` |

Keep the CCD's existing explicit calibration and acquisition settings.
The I2C facade's calibration geometry comes from the actual Newton detector.
The USB Kymera route is unchanged (`i2c_camera_ds` remains empty).
Prepare V0 initializes the camera before the spectrograph; Andor cold
initialization gets a bounded 60 s RPC deadline. A timeout is never replayed
as a second initialization command.

Close SOLIS before Prepare. Never run two native SDK owners against Newton.
Before restarting its Tango server, use the existing verified warm-up/release
sequence; do not kill a cold camera owner or remove camera power early.
Original property backup and native probe evidence are under
`.tmp/v0-preparation-20261119` on Everest.

Date:
- 2026-04-13

## Implemented Direction

The Andor stack in PyConlyse is now being migrated to a unified `pylablib` backend:

- `DS_ANDOR_CCD`
  - Newton / other SDK2-era CCD cameras
  - uses `pylablib.devices.Andor.AndorSDK2Camera`
- `DS_ANDOR_SPECTROGRAPH`
  - Shamrock / Kymera spectrographs
  - uses `pylablib.devices.Andor.ShamrockSpectrograph`
- `DS_SPECTROSCOPY_client`
  - combined desktop client window for CCD + spectrographs

## Key Practical Choices

### 1. Camera orders are now frame-group based

The old Andor server logic effectively counted individual rows, which breaks multi-track payloads like:

- `2 x 1064`
- `5 groups of (2 x 1064)`

The new logic treats each acquisition frame as a unit and appends the whole multi-track frame to the order.

## 2. Wavelength axis is no longer cast away

The old base camera flow cast ordered payloads to `uint16`, which destroys floating-point wavelength calibration.

The Andor CCD server now returns order payloads as `float32`:

- row `0`: wavelength axis
- following rows: spectral tracks grouped frame-by-frame

## 3. Newton can be linked to a spectrograph in software

The CCD server keeps a `linked_spectrograph_ds` property.

If that property points to an Andor spectrograph Tango DS, the CCD server tries to use its `calibration` attribute as the live wavelength axis.

Fallback order:

1. linked spectrograph calibration
2. static `wavelengths` device property
3. pixel index axis

## 4. Web UI must treat Newton as spectra, not RGB image

The old browser camera client expects 3-channel image data.

For Newton TRAPS operation that is the wrong abstraction, so a dedicated spectroscopy page is preferable:

- plot track 1 / track 2 directly
- expose CCD trigger and exposure controls
- expose Shamrock / Kymera center wavelength, grating, slit control

## Deployment Notes

To run the new stack on the control PC:

1. install `pylablib` into the active PyConlyse environment
2. ensure Andor SDK2 DLL path is reachable
3. ensure Shamrock DLL path is reachable for spectrographs
4. set Tango device properties:
   - camera `dll_path`
   - camera `linked_spectrograph_ds` when applicable
   - spectrograph `dll_path`
   - spectrograph `shamrock_dll_path`
   - spectrograph `pixel_number`
   - spectrograph `pixel_width_um`

## Runtime Caveat

The pyLabLib documentation notes that for some Shamrock/Kymera setups it is recommended to open the camera connection before the spectrograph connection, especially when the spectrograph communication goes through the Andor camera path.

This means the final deployment still needs one hardware validation pass on the Windows host with the real Newton + Shamrock/Kymera chain.
