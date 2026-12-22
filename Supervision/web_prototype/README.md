# ELYSE SuperVision web layout prototype

Dependency-free layout prototype and optional local offline analysis UI based on:

`Supervision/analysis/screenshots/0_SUP_ELYSE_front_panel_full.png`

It preserves the familiar legacy information architecture while fitting the
main operator surface into one desktop viewport:

- lifecycle controls on the left;
- legacy system tabs across the top;
- selected system workspace in the center;
- vacuum/history and beam diagnostics below;
- beam-line setpoints on the right;
- right rail collapses below 1280 px.

All hardware-affecting controls are disabled. The prototype contains no PSP,
Tango, DAQmx, or Acquisition adapter. The optional local service handles only
offline JSON previews; it does not contact equipment or the accelerator LAN.

The familiar layout does not prescribe control transport. The server will
resolve each magnet through its current Device Server/iTest or legacy owner;
retired DAQmx paths cannot be used as fallback. Requirements and local mapping
candidates are recorded in
`Supervision/integration_analysis/MAGNET_CONTROL_OWNERSHIP.md`.

## Run locally

```powershell
py -3.11 -m http.server 8765 --bind 127.0.0.1 --directory C:\dev\pyconlyse\Supervision\web_prototype
```

Open `http://127.0.0.1:8765/`.

In static mode, only tab selection and the responsive settings rail are
interactive. Analysis controls stay disabled and `shadow.js` makes no requests.

For the functional offline analysis UI, run from
`C:\dev\pyconlyse\Supervision\python_reconstruction`:

```powershell
$env:PYTHONPATH = "src"
py -3.11 -m supervision_reconstruction.service --port 8766
```

Open `http://127.0.0.1:8766/`. Only this service's HTML response enables the
local API. **Diag** previews individual or 21-magnet zero-current intentions;
**Messages** shows the durable shadow journal; **Monitoring** reports coverage
and source-integrity blockers. Every preview is `NOT_EXECUTED`, not a setpoint,
physical measurement, or stop. The browser does not infer routes or substitute
preview values into current readouts. No hardware control is enabled.

## Mixed-magnet Alimentations view

Alimentations now includes 21 familiar equipment labels: ten historical direct
controls, nine diverted controls, and two BCD aliases whose beam-line association
is unresolved. Eight iTest routes are local configuration candidates; 13 current
owners are unknown. Candidate does not mean deployment-verified. Setpoints and
measured currents are unavailable (`—`), not zero. H1/V1 rail placeholders also
avoid fictitious zero-current readings.

The Python offline registry is the snapshot source; `magnet-registry.js` is
display-only and is tested against `tools/export_magnet_registry.py` exactly.
The browser never uses this snapshot to dispatch a command. Expand route
diagnostics to inspect explicit iTest slot IDs and historical/retired fields.

Browser validation on 2026-10-02: all 21 rows fit at 1920x1080 without scrolling;
1200x800 retains panel scrolling without horizontal/page overflow. Closed
settings drawer is inert; open/close returns focus correctly. All 19 hardware
buttons remain disabled. Screenshots: `qa_magnets_1920x1080.png` and
`qa_magnets_1200x800.png`. These are prototype captures, not live hardware screens.

On 2026-10-03, measurement candidate metadata and a quality column were added.
All 21 quality badges display `Indisponible` / `UNKNOWN`, not hardware fault or
output OFF. Diagnostics identify eight `currents_meas` / `ids` candidates and
13 unresolved measurement sources. The display contains no actual samples and
does not perform freshness arithmetic in the browser; this belongs to the pure
Python `domain.magnet_readback` projection and its future server integration.

Updated QA preserves previous captures:
`qa_readback_1920x1080_2026-10-03.png` and
`qa_readback_1200x800_2026-10-03.png`. All 21 rows still fit at desktop resolution;
the responsive layout has no horizontal overflow. Keyboard Escape closes the
settings drawer, restores toggle focus, and makes the closed drawer inert.

## Offline service acceptance

Browser checks on 2026-10-03 confirmed:

- All 21 equipment rows and 21 unavailable-quality badges remain present.
  At 1920x1080 all rows fit; 1200x800 uses internal panel scrolling without
  horizontal/page overflow. All 19 hardware buttons remain disabled.
- A single current preview exposes route/limit/transport blockers. A group
  preview reports 21 blocked, zero resolved, and `NOT_EXECUTED`. Retrying either
  intention retains its record ID and does not increase journal count.
- The journal survives service restart. During service loss preview controls
  lock; **Revérifier le service local** restores analysis after recovery without
  losing the current page's retry key. Restart never queues a hardware action.
- All nine system tabs select exactly one panel. The settings drawer closes
  with Escape, restores toggle focus, and becomes inert/`aria-hidden`.
- Static port 8765 keeps preview/group/recheck controls disabled. The offline
  service snapshot reports 39 application VIs, 126 catalog VIs, and zero verified
  replacements, with protected-VI and source-hash blockers visible.

Captures preserve earlier QA: `qa_offline_service_1920x1080_2026-10-03.png`,
`qa_offline_service_1200x800_2026-10-03.png`, and
`qa_offline_coverage_1920x1080_2026-10-03.png`. These are local offline UI
captures, not live accelerator or LabVIEW evidence.

Python checks: 32/32 service tests and 164/164 domain tests pass. Full catalog
integration remains 208/209 because the extracted main VI hashes differently
from its archived evidence identity. Source files and catalog hashes were not
changed to hide the mismatch. This phase completes the offline preview/journal
integration; it does not complete VI conversion or LAN operation.
