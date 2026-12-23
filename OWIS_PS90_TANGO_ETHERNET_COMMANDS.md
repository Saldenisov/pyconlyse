# OWIS PS90 Direct Ethernet Command Reference for Tango Development
This document captures the command set and working sequences for controlling an OWIS PS90 over direct TCP (`port 8777`) without `ps90.dll`.
It is intended for implementing/maintaining a Tango Ethernet controller class.

## Everest Ethernet validation, 23 December 2026

The V0 long delay line uses axis 3 on `manip/general/DS_OWIS_PS90_IP` via `DS_OWIS_PS90/2_IP`. This server uses the Python TCP client at `10.20.30.134:8777`. The separate `DS_OWIS_PS90/1` process uses the DLL. Updating that DLL would leave the Ethernet path unchanged. Only the owning process should open this controller connection.

An exclusive read-only session with the IP server stopped returned the following values. They identify this controller and its current settings. The downstream bridge model and serial settings were not read.

| Query | Reply without the final CR |
|---|---|
| `?SERNUM` | `25010013` |
| `?VERSION` | `PS90-V9.1-20230813n` |
| `?TERM` | `0` |
| `?ASTAT` | `RRRMUUUUU` |
| `?MCSTP1`, `?MCSTP2`, `?MCSTP3` | `50` each |

Every response ended in CR. The Tango client reads full ASCII lines with a single deadline and accepts CR, LF and CRLF. One TCP receive may contain a prefix, a whole line or several lines. Only an outstanding action may supply an optional `OK`. The client rejects ambiguous replies and leaves only a stop attempt available on the affected socket until recovery. A successful send cannot prove physical rest. Logging at DEBUG on `owis_ps90_tcp` gives per-command elapsed time. The first loss of framing logs the peer, command name and elapsed time at WARNING.

A normal idle poll on three ready axes uses one serial check, one global state vector and three separate counter reads. A motor command, direct status request or follow timer still needs its own fresh evidence. The read-only TCP check used 24 queries of each type, a 5 ms configured client delay and 40 ms between queries. Median elapsed time was 8.96 ms for `?CNT3` and 8.79 ms for `?ASTAT`. All 48 returned in a single receive. Fragmentation is a reproducible offline defect in the former reader. This short run does not establish how often it happens on the bench.

## 1) Transport and protocol basics

- TCP endpoint `<controller_ip>:8777`, ASCII commands terminated with CR.
- Queries return data. Action acknowledgements depend on the terminal mode.
- Current Tango defaults are a 5 s socket timeout and 5 ms client delay. The vendor wrapper adds separate waits.

## 2) Commands verified working
## 2.1 System / identification
- `?SERNUM` -> controller serial number
- `?VERSION` -> firmware version
- `?ERR` -> error code (observed `0` for no error)
- `?MSG` -> last message text (e.g. `00 NO MESSAGE AVAILABLE`)
- `?TERM` -> terminal mode
- `TERM=2` -> set terminal verbosity (useful for diagnostics)

## 2.2 Axis state and control (axis 1 examples)
- `?ASTAT` -> global axis status summary string
- `?AXIS1` -> numeric axis state (observed `1` on current hardware)
- `AXIS1=1` -> release/activate axis channel for operation
- `INIT1` -> initialize axis 1
- `MON1` -> motor on command (accepted but can report wrong state depending on sequence)
- `MOFF1` -> motor off
- `STOP1` -> stop movement

## 2.3 Motion / position
- `?CNT1` -> current position counter (controller units)
- `?PSET1` -> current target position
- `ABSOL1=1` -> absolute mode
- `ABSOL1=0` -> relative mode (controller behavior should always be validated)
- `PSET1=<value>` -> set target
- `PGO1` -> execute move to target
- `PVEL1=<value>` -> set positioning velocity (controller units / s)
- `?PVEL1` -> read positioning velocity

## 2.4 Configuration/status queries seen on current controller
- `?MOTYPE1` -> motor type (observed `2` for stepper)
- `?MCSTP1` -> microstep parameter (observed `50`)
- `?SMK1` -> state/mask-like parameter (observed values like `0000`)

## 3) Commands tested but not accepted on current controller
These returned empty response + message like `05 WRONG COMMAND ERROR`:
- `?APTS1`, `?MSTA1`, `?MPOS1`, `?MOV1`, `?AXST1`, `?POS1`
- `MOVE1=...`, `TARGET1=...`, `REL1=1`, `ABS1=...`, etc.

Keep unsupported commands out of Tango class logic unless firmware-specific validation is added.

## 4) Historical bench sequence for an isolated controller
Use this sequence for deterministic behavior:

1. Connect TCP socket
2. `AXIS1=1`
3. `INIT1`
4. Set velocity (`PVEL1=...`)
5. Wait until ready (`?ASTAT` first character should indicate ready)
6. `ABSOL1=1`
7. `PSET1=<target_cnt>`
8. `PGO1`
9. Poll `?ASTAT` and `?CNT1` until stable/ready
10. Check `?ERR` and `?MSG`

For return move, repeat steps 7–10 with the original position target.

## 5) `?ASTAT` interpretation observed in tests (inference)
Observed first-character transitions for axis 1:
- `I...` -> not initialized
- `R...` -> initialized/ready
- `T...` -> moving (transient)
- `O...` -> motor off / standby-like
- `U...` -> unused axis slots

This mapping is inferred from live behavior and should be kept configurable per firmware revision.

## 6) Unit conversion for mm-based motion
For the direct TCP adapter, `units_per_mm = revolution * gear_ratio * MCSTP / pitch`. A missing or malformed microstep value blocks conversion. The velocity uses `PVEL = round(speed_mm_s * units_per_mm * tcp_velocity_scale)` with any axis-specific override.

The verified long line on axis 3 has `pitch=5`, `revolution=200`, `gear_ratio=1` and `MCSTP=50`. Its scale is 2,000 counts/mm. Unit tests using 200 counts/mm have a different setup.

## 7) Tango class design mapping (Ethernet-only backend)
Suggested method mapping:
- `connect()` -> open socket
- `disconnect()` -> close socket
- `send(cmd)` / `query(cmd)` -> low-level transport
- `init_axis(axis)` -> `AXIS{axis}=1`, `INIT{axis}`
- `set_velocity(axis, vel_mm_s)` -> convert to units and call `PVEL`
- `move_absolute_mm(axis, mm)` -> convert and call `ABSOL=1`, `PSET`, `PGO`
- `move_relative_mm(axis, dmm)` -> read `CNT`, compute target, then absolute move
- `stop_axis(axis)` -> `STOP{axis}`
- `get_status(axis)` -> parse `?ASTAT`, `?AXIS{axis}`, `?ERR`, `?MSG`

## 8) Safety checks to enforce in Tango commands
- Always read limits from Tango DB (`limit_min`, `limit_max`) before moves
- Reject out-of-range mm targets before sending `PSET`
- Use motion timeout watchdog and fail to safe state on timeout
- Only query diagnostics while the stream remains synchronized.
- If delivery of a motion command is unknown, never resend it automatically or infer a safe power-off. A stop request must be followed by verified stationary readbacks. Keep unresolved movement visible to the operator.

## 9) Historical manual session with axis 1 on the bench

These commands change controller state and move an axis. The sequence predates the current stage configuration. Use the site Tango controls for the installed stages.
```text
?SERNUM
?VERSION
?ASTAT
AXIS1=1
INIT1
PVEL1=1200
ABSOL1=1
PSET1=7000
PGO1
?CNT1
?ASTAT
PSET1=1000
PGO1
?CNT1
?ERR
?MSG
```

## 10) Notes for future development
- Keep direct-socket backend as primary path when USB is unavailable.
- Keep DLL backend optional/fallback only.
- Add a firmware capability probe at startup (command support matrix).
- Persist verified command set per controller serial if multiple PS90 variants are used.
