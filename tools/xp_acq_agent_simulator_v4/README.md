# ELYSE acquisition XP agent

Python 3.4-compatible, fail-closed bridge for the legacy `ACQUISITION.vi` host.

Current release provides:

- length-prefixed TCP/JSON command service;
- NI-DAQmx device and channel discovery without task creation;
- recovered task/channel/calibration inventory;
- recovered AI/DI task constructors behind an explicit resource-reservation gate;
- deterministic simulation mode;
- stateful emulation of the recovered digital, analog, and counter output image;
- synthetic acquisition snapshots for `idle`, `beam_ready`, and `fault` scenarios;
- `PSP_Supervision.vi`-compatible scalar snapshots with 472 recovered raw
  card-field names and `channel:value:source_timestamp` payloads;
- JSONL audit log and idempotent request IDs;
- pure conversion functions for recovered calibration formulae;
- an unconditional hardware-write block.

It deliberately does **not** create DAQmx tasks, reserve devices, change output
states, or expose the recovered task constructors through the network service.
It also does not reproduce the 23 mutating event procedures. Output support remains
blocked until polarity, wiring, interlocks, safe values, and rollback behaviour
are commissioned against the real installation.

## XP deployment

1. Install Python 3.4.4 x86 from the verified offline bundle.
2. Run the bundle's `install_offline.py` from IDLE to install the pinned wheels.
3. Copy this directory to `C:\elyse_acq_agent`.
4. Run `discover_once.bat` only while LabVIEW is stopped or when the operator has
   explicitly accepted concurrent read-only NI-DAQmx enumeration.
5. Run `start_agent.bat` for the command service.

The production configuration binds to `10.20.30.10:8765` in `discover_only`
mode. `allow_hardware_writes` must remain `false`; setting it to `true` aborts
startup.

## Protocol

Each message is a four-byte unsigned big-endian payload length followed by a
UTF-8 JSON object:

```json
{"id":"request-1","command":"ping","params":{}}
```

Supported commands include `ping`, `initialize`, `get_status`,
`get_capabilities`, `get_channel_summary`, `discover_hardware`,
`describe_legacy_tasks`, `get_snapshot`, `set_simulation_scenario`, and
`advance_simulation`, `set_simulated_digital_output`,
`set_simulated_analog_output`, `set_simulated_counter_output`, and
`reset_simulated_outputs`, `get_psp_catalog`, and `get_psp_snapshot`. See
`PROTOCOL.md` for the migration contract.

Simulation output commands mutate memory only. Every acknowledgement and
snapshot reports `hardware_writes: false`; the discover-only backend rejects
the same commands. This lets supervision exercise the future output contract
without creating or writing any NI-DAQmx task.

Start the safe simulator with `start_simulator.bat`. It creates no NI-DAQmx
tasks and performs no hardware access. A client can stream compact telemetry:

```text
C:\Python34\python.exe demo_stream.py --host 10.20.30.10 --scenario beam_ready
```

## Tests

```text
C:\Python34\python.exe -m unittest discover -s tests -v
```
