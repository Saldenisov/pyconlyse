# ELYSE acquisition TCP contract

## Boundary

The XP process is a hardware-adjacent agent, not a web server. A modern
PyConlyse/Tango backend connects to it over TCP and exposes browser-facing HTTP
and WebSocket APIs. This keeps browser dependencies and authentication off the
unsupported XP host.

## Framing

Each frame contains a four-byte unsigned big-endian payload length followed by
one UTF-8 JSON object. Maximum payload size is 1 MiB. Every request carries a
unique `id`; duplicate IDs with identical content are idempotent, while reuse
with different content is rejected.

Request:

```json
{"id":"b29...","command":"get_snapshot","params":{}}
```

Success:

```json
{"id":"b29...","ok":true,"result":{}}
```

Failure:

```json
{"id":"b29...","ok":false,"error":{"code":"command_error","message":"..."}}
```

## Simulation lifecycle

1. `initialize` creates only in-memory state.
2. `set_simulation_scenario` selects `idle`, `beam_ready`, or `fault`.
3. `get_snapshot` returns complete emulated acquisition state.
4. `advance_simulation` advances deterministic time for tests.
5. `set_simulated_digital_output`, `set_simulated_analog_output`, and
   `set_simulated_counter_output` mutate only the in-memory output image.
6. `reset_simulated_outputs` restores the all-off/zero safe image.

The snapshot mirrors the recovered LabVIEW raw I/O geometry: 144 analog inputs,
176 digital inputs, 112 digital outputs, 40 analog outputs, and 8 counter
outputs. Output acknowledgements always carry `simulated: true` and
`hardware_writes: false`. No DAQmx task is created by these commands.

The same `get_snapshot` response envelope is retained when the backend later
changes from `simulation` to `discover_only` and then to commissioned DAQmx
input/output adapters.

## Cutover sequence

1. Web supervision and integration tests use simulation exclusively.
2. Read-only DAQmx discovery validates installed driver and device inventory.
3. Input tasks run in shadow mode while LabVIEW remains authoritative.
4. Output polarity, safe states, interlocks, and rollback are commissioned.
5. One configuration change selects the production adapter; TCP clients do not
   change.
