# Elysium2 neutral density filter

The two beamlines use the same physical KST101. Its Tango address is
`elyse/motorized_devices/ND_FILTER`. The Starter instance is `DS_Kinesis/ND`.
Use Equipment → Motorized Devices → Kinesis · Thorlabs ND filter, or the ND
control in V0 and VD2 Alignment.

## Commissioning

The Elysium2 pyconlyse312 environment supplies PyTango, pylablib and pyft232.
The USB driver is FTDI D2XX. Keep the desktop Kinesis application closed
while Tango owns the USB connection. If Kinesis already has the device
open, close it and click Reconnect. Connecting does not home the actuator,
write a position reference, enable the output or set a target.

Install the motion/kinesis folder and DS_Kinesis.bat under DeviceServers.
For a new database run add_ds_Kinesis.py once, then start DS_Kinesis/ND
from the Elysium2 Starter. Restarting Web is unnecessary for this device
because the frontend uses the generic Tango attribute and command routes.

## Position scale and verification

The selected Kinesis profile is HS ZST6(B) for USB serial 26002115.
This unit reports 4294967295 as the APT serial in the Kinesis log and
over USB. Open by USB serial and check the KST101 model, hardware revision
3, single channel and stage ID 32. The installed controller uses
24 × 2048 × 76 / 0.5 = 7,471,104 counts/mm. The generic ZST scale in
pylablib differs, so the driver requests raw counts. The default 0–6 mm
limits match the drive profile. Tango properties min_mm and max_mm can
narrow this range. Check the installed linkage before extending travel.

The status comes from the step counter. There is no encoder feedback,
angle calibration or optical attenuation calibration. After power loss,
check the reference before moving. The 2026-12-15 Web test read 1,270,088
counts initially, 1,195,377 at 0.1600 mm and 1,270,088 after returning
to 0.1700 mm.

Read `filter_status` for current counts and state. Pass
`[observed_counts, target_mm]` to `MoveChecked`. Both step buttons use
absolute targets so a stale browser cannot apply a relative step twice.
`Stop` requests a profiled stop. Check the controller locally if USB
communication fails. Reconnect never retries a move.
