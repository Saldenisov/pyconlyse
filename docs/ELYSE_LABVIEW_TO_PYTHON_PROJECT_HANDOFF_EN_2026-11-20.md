# ELYSE: migration of LabVIEW instrument control to Python servers

## Technical and presentation handoff

**Prepared:** 20 November 2026  
**Language:** English  
**Purpose:** A self-contained factual account for another chat preparing the final project presentation.  
**Evidence window:** Mainly 21 September–17 November 2026. Later preparation of the presentation and this document is excluded from the reported development metrics.  
**Project workspace:** `C:/dev/pyconlyse`  
**Related presentation:** *ELYSE • Migrating LabVIEW Instrument Control to Python*, 20 slides; Page ID `page_a974bb1e62f08191a5b2f4e52fe09c2d`, artifact reference `artifact_external_fde61eab-6437-484f-8ae9-863b0b982d13`.

This document describes historical development and selected commissioning results. It is not a live status report, a startup procedure, or evidence that the current computers contain a particular software version. Reading it does not authorize equipment operation. At the end of the reported experiment, the operator returned operation to the LabVIEW VIs; a USB-capable Python update remained staged for a subsequent handover.

## 1. Project in one paragraph

The ELYSE project sought to reproduce the behavior of an established LabVIEW control system in Python services while retaining access to legacy National Instruments hardware and integrating operation with Tango and the Pyconlyse web interface. The task involved two cooperating applications, Acquisition and SuperVision, rather than one isolated VI. The initial approach reconstructed behavior from native LabVIEW diagrams and screenshots. LVKit subsequently made the VI structures searchable and generated Python drafts, but its output required source-level review, converter corrections, independent models, and tests. Selected components were qualified offline, and later Python servers were exercised on real equipment under operator supervision. The result was a migration method, explicit card ownership and telemetry contracts, and selected working hardware paths. Complete installation equivalence, all native telemetry banks, nominal-current Chroma commissioning, and the camera-rate diagnosis were not established by the evidence summarized here.

## 2. The actual engineering question

The central question was: **Can the controller behavior encoded in complex graphical VIs be reconstructed sufficiently precisely to operate the same installation through maintainable Python servers?**

This is broader than translating mathematical expressions or replacing a graphical language with textual syntax. The relevant behavior includes:

- Ordered initialization and shutdown sequences.
- Concurrent acquisition, command handling, projection, and serial polling loops.
- Persistent local and shared state.
- NI task references and ownership across two computers.
- Numeric representations, scaling, channel order, and polarity.
- Operator requests propagated through shared variables and event signaling.
- Driver calls, returned error clusters, partial execution, and recovery.
- Camera acquisition and transport without blocking unrelated control work.
- Instrument communication and readback through legacy interfaces.

A plausible Python program is insufficient if it changes any consequential part of this contract. The project therefore separated source reconstruction, generated-code qualification, controller simulation, transport qualification, and hardware commissioning.

## 3. Original installation and deployment constraints

### 3.1 Three principal computers

| Location | Role in the project | Relevant boundary |
| --- | --- | --- |
| Acquisition, `10.20.30.10` | Legacy hardware-control computer; NI input/output and equipment procedures | Windows XP; deployed runtime used 32-bit Python 3.4 and compatible installed drivers |
| SuperVision, `10.20.30.2` | Operator interface, synchronization, camera acquisition, and shared control/state exchange | Separate NI resources, including its own timing tasks and NI1409/IMAQ camera path |
| Everest | Development workstation, Tango integration, Pyconlyse web interface, telemetry display, analysis, and packaging | Modern development and evaluation environment; not interchangeable with the XP hardware runtime |

The Acquisition-side card families included NI6071E, NI6220, NI6703, DIO96, and NI6602. SuperVision also owned NI6602 counter tasks and NI1409/IMAQ imaging. The same card family appearing in both applications did not imply shared physical ownership.

Native VI inspection and modification required **32-bit LabVIEW 2012** for compatibility with the installation and its dependencies. An installed 64-bit LabVIEW instance was not a valid substitute for this work. The offline converter evaluation used a separate modern Python environment; that environment was not the deployed XP interpreter.

### 3.2 Why replacing only the user interface was insufficient

Acquisition was already a hardware-control server in functional terms, even though its implementation was a LabVIEW application. It received operator intent from SuperVision and translated that intent into NI and serial operations. A replacement web page therefore could not substitute for Acquisition simply by displaying its variables.

The replacement architecture kept hardware access near the installed drivers and exposed named equipment operations to higher layers. Web and Tango clients submitted intent; server-side controllers owned procedure ordering, resource state, and adapter calls.

### 3.3 Source identity mattered

The pinned original Acquisition library was:

```text
C:/dev/ELYSE-ACQ-analysis/source/10.20.30.10/ACQUISITION.llb
SHA-256: EB7C08800823D025F1B4F9E8EEA89ED9878F0CF00A02427871583B99989B2F8A
```

The library contained 17 members. Some had `2_SUP` names despite belonging to the Acquisition archive. Similarly named SuperVision VIs could differ in wiring and termination behavior. Filenames alone were therefore insufficient to establish identity or behavioral equivalence.

## 4. The structure hidden inside the original Acquisition VI

The native review described five outer lifecycle phases: preparatory state, task/shared-variable/serial initialization, concurrent operation, conditional controlled stop, and cleanup. Initialization could write nonzero analog values and start counters; it was not a read-only discovery step.

The runtime contained five concurrent loops. Their responsibilities and visible waits help explain why a line-by-line or top-to-bottom translation would be misleading.

| Loop UID | Recovered responsibility | Visible scheduling feature in the saved source |
| --- | --- | --- |
| `102` | Event dispatch, shared-variable command/status exchange, `DPS` signaling, counter updates, and water-related stop logic | 20 ms event timeout; 26 top-level event selectors |
| `203` | NI6071E read, DIO96 read/write, NI6703 write, bank publication, and command/readback discrepancy processing | Seven ordered subframes and an 80 ms loop wait |
| `20601` | Assembly and publication of derived/display values, including `VAM-A` | Three subframes and an 80 ms wait |
| `47483` | NI6220 acquisition, means, and WCM-related projections, including `VAD`/`VAM-S` | 15 ms visible wait; an NI6259 alternative was diagram-disabled |
| `59483` | Two TPG300 serial pressure/status sessions | Ordered 500 ms waits |

These are source-level responsibilities, not a claim that each loop physically samples at the reciprocal of its wait. Execution time, blocking calls, event arrivals, and device behavior also contribute.

The five loops shared a Boolean stop request but did not necessarily observe it on the same iteration. An enclosing sequence waited for them to finish. Shutdown itself contained nested cases and sequences, rather than a single undifferentiated stop operation.

The review also exposed a distinction between a label and executable logic. In one controlled HT descent, a caption referred to 6.5 kV, whereas the wired comparison used command `< 6.6`, with a decrement of `0.1` and a `500 ms` wait. That discrepancy illustrates why labels could guide navigation but could not replace wire tracing. It does not establish a complete physical HT shutdown contract.

The source census reported 390 runtime frames and 26 top-level event selectors. A later raw-diagram census reported 533 diagrams across the 17 members. These counts refer to different structural units. Opening all 15 statically reachable VIs in native LabVIEW was not equivalent to manually proving every frame, wire, or error branch.

## 5. Approach 1: reconstruction through screenshots and native LabVIEW

### 5.1 Method

The first approach used the native LabVIEW environment as the primary visual reference. The operator and assistant navigated the original diagrams, expanded sequence frames and cases, captured screenshots, and traced the wires connecting calls, locals, shared variables, references, Booleans, and error clusters.

The practical loop was:

1. Identify a root VI or subVI and preserve its source identity where available.
2. Open the relevant diagram in native LabVIEW.
3. Navigate nested cases, loops, and sequence frames.
4. Determine which terminals actually drive each operation.
5. Write a behavioral account or explicit Python model.
6. Return to the diagram when a guard, type, reference, or state transition remained ambiguous.

Screenshots were engineering evidence and navigation records. They were especially useful for resolving direction, selectors, execution ordering, and differences between a caption and a wired constant.

### 5.2 Strengths

Native inspection could expose a parser error directly. It also helped identify Diagram Disable structures, empty cases, event signaling, and locals whose meaning depended on where they were read or written. The native stop-terminal wiring, for example, resolved a parser label that ambiguously referred to both a Boolean and an array-related value.

### 5.3 Limits

Screenshot-driven reconstruction was slow and difficult to scale across hundreds of nested diagrams. A screenshot could omit the active selector, a distant producer, a tunnel source, or part of an error path. Capture-time source hashes were not consistently available. Native screenshots of a related SuperVision helper could corroborate topology without proving the exact Acquisition member.

The approach therefore established essential reference points but did not yield automatic whole-application coverage. Its role continued after LVKit was introduced: native diagrams remained a check on extracted structure and generated code.

## 6. Approach 2: LVKit extraction, generated drafts, and reconciliation

### 6.1 Tool and environment

The project used [LVKit](https://github.com/pragmatest-dev/lvkit), pinned at version `0.8.6`, upstream commit:

```text
d8058677e15c47094e725439bd72417fe9527754
```

The working checkout was `C:/dev/ELYSE-ACQ-analysis/converter/lvkit`. The qualification report records an offline Python 3.11.9 environment with `pylabview 0.1.2`, `networkx 3.6.1`, and `pydantic 2.13.5`. An older installed LVKit 0.8.4 distribution was retained separately. Imported converter code came from the pinned checkout with project overlays, not from an assumed system-wide installation.

LVKit made structures, terminals, types, and nested diagrams searchable and supplied Python drafts from recovered graphs. Project-specific work added reviewed bindings, converter corrections, wire validators, test fixtures, and hardware/controller adapters.

### 6.2 What LVKit changed

The second approach replaced repeated visual searching with a reproducible extraction-and-review loop:

```text
Pinned VI/LLB source
    -> extracted graph, terminal identities, and type information
    -> candidate Python text
    -> native-wire and independent-model comparison
    -> converter correction or explicit rejection
    -> bounded qualification receipt
    -> separately implemented and tested controller/adapter integration
```

This was not a one-click conversion of the installation. A successful parse established structural readability. Successful code generation established a draft. Compilation established syntax. Behavioral qualification required a defined contract and independent evidence. Hardware acceptance remained a separate step.

### 6.3 Treatment of unresolved code

Batch-generated modules were quarantined, commonly as `.py.txt`, and compiled without being imported or executed. Unresolved terminals, types, driver calls, and placeholders remained visible. Qualification of selected pure fragments used a restricted AST grammar and injected inspected helpers or fake task objects. The reports explicitly state that this gate was not a general Python security sandbox.

Whole-program unresolved behavior was not hidden by inserting nominal values or pretending that a missing dependency succeeded. In several cases, a corrected converter became more restrictive and rejected a draft that an earlier version had incorrectly emitted.

### 6.4 Reproducibility and overlays

The project preserved source hashes, converter fingerprints, generated-text hashes, fixture identities, and receipts. Complete overlay patches targeted the pinned upstream commit; they were not intended to be stacked indiscriminately on earlier complete overlays. Concurrent work in a shared converter checkout required freezing and requalifying a build before assigning results to it.

A Windows extraction-cache collision was observed during concurrent checks of the same VI (`WinError 5` during XML replacement). Serial reruns passed, but the cache race itself was not thereby fixed. This is a concrete example of a tooling constraint distinct from VI semantics.

## 7. Converter defects that changed program meaning

### 7.1 While Loop iteration reduced to a constant

The original Acquisition NI6602 writer polls completion using a predicate equivalent to `Done == True OR i > 20`. The earlier converter emitted `0 > 20` for the iteration-dependent part. If `Done` remained false, the bounded exit disappeared.

The correction bound the actual iteration terminal to a loop-specific counter, evaluated the stop condition in the appropriate order, and tested the zero-based boundary explicitly. Twenty-three traces covered completion first becoming true at indices 0–21 and a never-complete trace. The latter terminated after 22 polls with final index 21 under the bounded component model.

**Important source distinction:** the saved SuperVision writer did not show the same explicit iteration-limit branch. Its completion polling could therefore stall that path if completion never arrived. A SuperVision screenshot cannot be presented as proof of the Acquisition iteration limit.

### 7.2 Property values confused with task references and errors

Property Nodes contain value terminals as well as reference and error terminals. The earlier emitter selected wired terminals without respecting these roles. It could compare a task-like reference as if it were the completion Boolean and pass a property value into a downstream task operation.

The corrected emitter correlated property rows with their value-terminal identities, preserved row order, and handled reference/error flow separately. Missing or ambiguous evidence caused generation failure. The complete NI6602 writer still failed a later gate with `property error input is unresolved`; qualifying nominal assignments did not resolve all DAQmx error behavior.

### 7.3 Nested cluster updates used incorrect flat indices

The initial comparison-helper conversion could overwrite unrelated fields, confuse repeated field names such as `orange`, or return `None` instead of the output cluster. The correction mapped depth-first indices to nested tuple paths and preserved by-value updates. Local-variable bindings were explicitly reviewed rather than inferred from front-panel display order.

One direct-line phase channel had its orange indicator wired to literal `False`, despite a nearby calculated comparison. The independent model preserved that exception. A generic deviation function would have produced a plausible but different controller behavior.

### 7.4 Numeric-array addition became list concatenation

The NI6703 writer required ten pairwise sums. Earlier generated Python used an expression of this form:

```python
sum_ = scaled + [0.0, -2.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
```

With two Python lists, this produces twenty elements. The typed LabVIEW primitive required a ten-element numeric result. The corrected emitter generated element-wise arithmetic while retaining concatenation for structures that actually represented array construction.

Four isolated scaling/offset fragments were checked against independently decoded archived constants. Their qualification did not extend to the complete writer, nonlinear formulas, every input shape, driver calls, or task lifecycle.

### 7.5 Numeric coercion omitted an intermediate representation

The saved Acquisition timing path was `DBL microseconds × 20.0 -> I32 -> U32 property`, rather than a direct DBL-to-U32 conversion. The earlier manual model also used an incomplete shortcut, so generated code was not the only possible source of error.

For finite products, the qualified component contract preserved ties-to-even rounding, I32 saturation, and subsequent unsigned interpretation of the signed 32-bit pattern. The negative and saturation boundaries distinguish this path from a direct unsigned conversion. The result was checked with an independent Decimal and signed-byte oracle over 4,143 paired fixtures, or 8,286 scalar conversions.

These are numerical semantics tests. They do not establish that every resulting value is an acceptable physical timing request.

### 7.6 Default cases, tunnels, and persistent indicators remained separate problems

A radioprotection graph exposed additional discrepancies: the native `0, Default` selector did not match a guessed parser default, a transition received the previous ordinate rather than the current case result, and an empty False case did not necessarily clear a persistent indicator. Explicit local bindings alone could not resolve these state and tunnel questions.

This example is useful in the final presentation because it demonstrates that manual Python models also required correction and that marker-free generated code was not a correctness criterion. The reviewed display helper was not itself evidence of installation-level radioprotection interlock coverage.

## 8. Quantitative offline qualification

The following counts describe different bounded contracts. They must not be summed into a single percentage of the installation that has been migrated.

| Qualified scope | Independent comparison | Recorded result | Boundary |
| --- | --- | --- | --- |
| Acquisition direct-line comparison helper | Literal tuple model and original wire validation | 234 fixtures | Pure helper; not native LabVIEW runtime equivalence |
| Acquisition deviated-line comparison helper | Literal tuple model and original wire validation | 230 fixtures | Same boundary; 464 combined helper fixtures |
| NI6602 polling and timing fragments | Fake task and clock | 23 polling traces and 4 timing vectors | Nominal component behavior; no real driver |
| NI6602 DBL/I32/U32 conversion | Decimal rounding and signed-byte oracle | 4,143 paired fixtures; 8,286 scalar conversions | Finite scalar timing path |
| NI6703 scaling and C8 offsets | Independently decoded original constants | 2,068 bank fixtures; 20,680 scalar results | Four isolated fragments, not complete writer |
| SuperVision vacuum-status helper | Exhaustive Boolean oracle | 8,192 combinations of 13 relevant inputs | One helper contract |
| TRANCON logarithm helper | Independent NumPy calculation | 270 numeric values | Cross-project converter regression; not ELYSE hardware coverage |

A frozen shared-parser receipt records 90 project tests and 130 subtests passing, followed by 98 selected LVKit tests. Other reports record earlier or overlapping lanes, such as 272 or 273 Acquisition model/controller tests and separate upstream suites. These are historical regression results with particular fingerprints. They are not unique additive counts, and this handoff did not rerun them against the current working tree.

### 8.1 Whole-corpus generation remained much less complete

| Recorded batch | Selected inputs | Generated drafts | Generation failures | Timeouts | Behavioral qualifications from the batch itself |
| --- | ---: | ---: | ---: | ---: | ---: |
| Initial SuperVision roots, no dependency loading | 38 | 18 | 19 | 1 | 0 |
| Initial TRANCON audit subset, no dependency loading | 334 | 24 | 310 | 0 | 0 |
| Frozen TRANCON Control-Client pilot, minimal dependency loading | 12 | 6 | 6 | 0 | 0 |
| Later Acquisition all-member triage | 17 | 10 | 7 | 0 | 0 |

The Acquisition batches and later shared-parser receipts belong to different converter fingerprints. One later pre-parser-change batch retained 60 unresolved diagnostics; the counter-upgrade batch retained 56. These numbers should not be mixed as if they came from one immutable run.

Typical generation blockers were unresolved `Mean.vi`, `System Exec.vi`, `chr62000 Initialize.vi`, and Property Node error inputs. The failures identified conversion/review work; they did not prove that the original VIs were invalid.

## 9. Python server architecture and ownership

### 9.1 Responsibility split

| Layer | Responsibility |
| --- | --- |
| Pyconlyse web interface and Tango integration | Present state and submit named operator intent |
| Procedure controller | Validate command/session/revision, execute reviewed ordered steps, record outcomes, and retain unresolved partial results |
| NI and instrument adapters | Own actual task/session handles; implement reviewed I/O and readback contracts |
| Telemetry service | Publish measurements, source, sequence, age, unavailable banks, and faults |
| Recording/display layer | Preserve source semantics and distinguish transport activity from fresh measurements |

The early architecture document described simulation-only execution. It must be read as a historical stage, not as a current description of every later package. Later commissioning introduced actual hardware adapters and card ownership, as reflected in operator records and diagnostic receipts.

### 9.2 Why ownership was a major part of the work

LabVIEW and Python could not both be assumed to own the same NI resources. Initialize, Deinitialize, server restart, failed cleanup, and handover to LabVIEW all needed explicit state. A restarted UI or an absent telemetry packet did not prove that a task had been released.

The commissioning record included `All owners retained`, initialization failures, delayed imports, and failures occurring after some resources had already been acquired. Correct recovery required identifying the actual owner, retaining unresolved resource state, and preventing stale or late worker results from being treated as a clean new session. Eleven Acquisition card owners were reported ready during commissioning; this count is not the number of VI files, bank records, or all physical cards in both computers.

Command freshness also mattered. Errors such as `COMMAND_LEASE_EXPIRED_OR_CONSUMED` belonged to command admission and state coordination. They were not, by themselves, evidence of defective NI electronics.

### 9.3 NI6602 timing across two owners

The saved shared synchronization cluster contained 32 timing fields and a selector. Selectors 1–16 routed Acquisition-side requests; selectors 17–32 routed SuperVision-side requests. Adjacent selector pairs referred to one delay/width pair. Each computer owned eight counter tasks in its own namespace.

The source review found potential scheduling and bounds issues in the shared-variable request/reset protocol. Resetting a selector to `-1` indicated attempted handling, not necessarily confirmed driver success. The Python models made owner-specific dispatch explicit and rejected out-of-range requests instead of reproducing an unchecked indexing path.

The project goal was to preserve hardware timing configuration. No claim that ordinary Python loop scheduling replaces NI hardware synchronization should appear in the final presentation.

## 10. Telemetry: source, freshness, and interpretation

### 10.1 Two distinct producers

The system supported two conceptually different telemetry sources:

1. A copied LabVIEW telemetry VI reading/publishing the original application data.
2. A native Python owner acquiring the banks implemented in Python after an accepted Initialize.

Forwarding data produced by a VI is not direct Python acquisition from a card. Likewise, a Python server being reachable does not prove that the VI sender is running or that native input polling is healthy.

### 10.2 One process with lifecycle-selected source

The 21 October v6 candidate specified one XP Python 3.4 process, with local Initialize, Deinitialize, and Stop server controls. In clean IDLE without an NI owner, it could accept framed XML from the copied VI on IPv4 loopback `127.0.0.1:8766`, using the saved cp1252 interpretation. Once Initialize was accepted, VI admission closed before native ownership began.

Successful cleanup and a new clean IDLE enabled VI admission again, but required a fresh receipt. Retained-owner faults did not silently fall back to LabVIEW. The standard bank contract contained 27 original records. At that candidate stage, 12 could be populated natively and 15 remained explicitly unavailable. Later reports of 27 populated VI banks must not be relabeled as 27 migrated native Python banks.

### 10.3 Freshness was not equivalent to connectivity

The telemetry contract needed to distinguish:

- Process/boot identity and measurement producer.
- Publication sequence and source sequence where available.
- Receipt time, sample age, and stale/unavailable state.
- Raw digital inputs, scaled analog values, last command images, and derived software status.

Retransmission must not refresh an old measurement's age. A packet delivered successfully can still contain stale or unavailable banks. A coherent software snapshot also does not imply simultaneous physical sampling across all cards.

This distinction explained why a connected watchdog could coexist with an unavailable camera or stale Acquisition banks. The conversation also recorded cases where the main VI's clock and values continued updating while the separate telemetry sender was not producing new XML.

### 10.4 Server stability and startup integration

The operator repeatedly encountered an unavailable Python server after an expected joint telemetry startup. Work therefore included startup shortcuts, an independent server-launch shortcut, process/socket inspection, receiver probes, and read-only checks of loaded VIs and launcher paths.

The historical launcher used the Acquisition Python runtime and `acquisition_control_server.pyw`; the copied installation was organized under `C:/ACQ_READY_20261030/runtime`. These are historical paths, not an instruction to start that version now.

The evidence summarized here does not establish one universal root cause for all interruptions. A process failure, blocked or absent sender, stale-data policy, launcher mismatch, and downstream display/network errors are different failure classes and should remain separate in the narrative.

### 10.5 RAM buffering and disk concerns

During disk-related troubleshooting, the operator requested no database recording and a bounded RAM FIFO of 1,000 snapshots. This was a selected operating mode for the test period. It did not establish that telemetry writing had caused a disk failure.

The telemetry transport candidate also used one immutable in-flight receipt and one replaceable pending packet to bound network buffering. That transport queue and the 1,000-snapshot history FIFO serve different purposes and must not be presented as the same structure.

## 11. Digital-input interpretation and the cooling case

The Canon/Section red indicators became a useful case study because the observable was an operator-interface color, but the causal path included cabinet contacts, raw inputs, derived state, and software stop logic.

The operator's contact checks reported approximately 4.85–5 V on normal feedback lines. Removing the relevant input produced the corresponding red state. Reported C3 logical inputs 1 and 7 were associated with connector contacts 47 and 35. The conversation contained several connector/terminal numbering conventions; any wiring illustration for external use should be checked against the actual commissioned pin map rather than reconstructed from these numbers alone.

The operator clarified that the indicators labeled 220 V concerned controller/PID supply or feedback and were not direct measurements of flow or heat removal. Mechanical flow indicators and the actual cooling system provided additional physical information unavailable in those two bits. A normal digital state could not prove that a compressor, valve, roof cooling unit, or heat rejection was functioning.

Observed behavior was that a feedback transition could stop temperature regulation; temperature could then rise. Bubbles, pressure changes, old/misplaced mechanical sensing, relay contacts, and control logic were discussed as candidate causes. The records do not identify one confirmed physical root cause for every transition.

A later requested software change used independent, nonblocking Canon and Section timers: 10 seconds of persistent fault before an alarm, followed by another 30 seconds before the existing cooling-stop action. Recovery before the relevant threshold would clear that pending episode. Raw inputs and independent protection were to remain unchanged. This is a recorded requirement; the materials examined for this presentation do not establish final integration and hardware acceptance of those counters in the installed 32-bit LabVIEW 2012 project.

This case supports a general engineering conclusion: preserve raw observations and document the path from those observations to an operator alarm or actuator command. Delaying a derived alarm, retaining a previous display value, and changing a protective function are different modifications.

## 12. Camera throughput: observation, alternatives, and open diagnosis

The operator reported an approximately 9 fps delivered/displayed image stream from a nominally 25 fps camera. These values correspond to different time budgets:

```text
Nominal source interval: 1 / 25 s = 40 ms
Reported delivered interval: 1 / 9 s ≈ 111 ms
```

The discrepancy did not by itself identify a network bottleneck. Nominal Ethernet capacity does not prove usable throughput, but a low display rate also does not prove that TCP or the network interface is responsible.

Candidate bottlenecks discussed during the project included acquisition cadence, waits in the containing VI loop, blocking IMAQ calls, image-copy ownership, repeated TCP connection setup, queue service, receiver processing, and display/recording cadence. The conversation referenced 30 ms camera-related pacing, an 80 ms outer-loop wait, and 500 ms waits in particular setup/error contexts. A wait in an error or initialization frame should not be automatically counted as a delay applied to every delivered frame.

The proposed architecture separated capture from network sending. A producer would make an owned copy of a completed frame and enqueue it; a separate sender would consume frames over a persistent connection. Queueing a reference to a mutable image buffer would not guarantee that the sender sees the intended frame. The chosen backpressure/drop policy would also determine whether the system favors bounded latency or retention of every image.

A synthetic image generator was prepared for `10.20.30.10` to probe the transport path at increasing rates without touching SuperVision or NI resources. The operator reported launching its benchmark command. No complete benchmark receipt establishing a final sustainable rate is included in the source set used here, so the presentation must not report 25 fps transport acceptance as achieved.

The discriminating measurement is a sequence of timestamps/counters at capture, owned copy, enqueue, send, receive, and display, with queue depth/drop counts and payload dimensions recorded. A source-rate measurement is necessary before treating 25 fps as the actual captured rate. Perceptible flicker alone is not a quantitative camera-rate measurement.

## 13. Equipment commissioning and the Focales problem

### 13.1 Staged procedure

The operator-led commissioning sequence was General, cooling, Chauffage, PREMA, and Focales. Focales operation needed to be split into distinct stages:

1. Cabinet and Chroma mains power.
2. Controller boot/readiness.
3. Communication and identity verification.
4. Initialization and setpoint handling, including saved-state recall where appropriate.
5. Readback validation.
6. Explicit OUTPUT activation.

These stages are not interchangeable. A timeout from an unpowered supply is expected and does not establish a communication defect. Conversely, a successful mains-power request does not establish that the cabinet actually supplied power. The operator confirmed physical panel illumination before meaningful communication tests.

The requested normal flow ultimately included restoring saved settings and activating outputs. Diagnostic runs deliberately stopped earlier or used small test values. The `*RCL 1` request belongs to the saved-state discussion; a recall command should not be described as executed in every read-only probe.

### 13.2 MOXA and COM-port interpretation

The Chroma units used serial communication through a MOXA Ethernet serial device presented as virtual COM ports on XP. Physical MOXA port numbers, Windows COM numbers, VISA ASRL names, and Chroma unit numbers were distinct identifiers.

During diagnosis, Focale 3 was moved to MOXA port 4, which the XP mapping identified as `COM3`; an earlier probe initially misread a blank MOXA monitor field. The probes were corrected before the successful diagnostic sequence. This mapping cannot be generalized to another driver installation.

Direct raw TCP access from Everest was considered, but available network membership did not establish that MOXA was configured to expose the expected raw serial socket. The investigation therefore continued through the XP virtual-port path instead of assuming that a reachable Ethernet device had an equivalent open TCP service.

### 13.3 Cable and port swaps constrained the fault

| Test on 17 November | Recorded observation | Inference permitted |
| --- | --- | --- |
| Focale 3 through the serial path after port changes | Corrupted identity responses persisted; port-4 receipt contained 6/6 corrupted replies | Serial-path problem persisted beyond one simple port assignment |
| Focale 2 using Focale 3's cable on MOXA port 2 / COM11 | 6/6 clean identity replies | That cable could carry a clean exchange with Focale 2 |
| Focale 3 over USBTMC | 3/3 clean identity replies | Focale 3's controller responded correctly through USB |

Taken together, these observations support a problem associated with Focale 3's RS-232 path rather than a general absence of communication capability in the supply. They do not isolate an internal connector, transceiver, interface configuration, or electronics component conclusively.

The operator read 9600 baud on Focale 3's panel. That observation alone did not verify every serial parameter or diagnose the persistent corruption. The final handoff should not simplify the result to a proven wrong baud rate or a proven bad MOXA device.

### 13.4 Instrument identities and final low-output test

The completed low-output receipt recorded these identities and resources:

| Unit | Identity reply | Resource in that test |
| --- | --- | --- |
| Focale 1 | `CHROMA,62024P-100-50,03.00,00479` | `COM12` |
| Focale 2 | `CHROMA,62024P-100-50,03.00,00289` | `COM11` |
| Focale 3 | `CHROMA,62024P-100-50,03.00,00483` | `USB0::0x1698::0x0837::006000000483::INSTR` |

All three supplies were tested with 0.10 V and a 0.10 A current limit. The instrument's actual current readbacks were substantially below the current limit:

| Unit | Voltage readback | Current readback | Final recorded state |
| --- | ---: | ---: | --- |
| Focale 1 | 0.1005989 V | 0.01199253 A | OUTPUT OFF; original zero setpoints restored |
| Focale 2 | 0.1085671 V | 0.01681304 A | OUTPUT OFF; original zero setpoints restored |
| Focale 3 | 0.0997168 V | 0.01097085 A | OUTPUT OFF; original zero setpoints restored |

The receipt recorded OUTPUT ON confirmation during each test and OFF afterward. The test established small-signal command and output control for those three paths. It did not establish nominal-current operation, thermal behavior, or all protection/recovery cases.

### 13.5 Analog telemetry did not yet constitute a calibrated current measurement

The same receipt preserved before/during/after analog telemetry. Focale 1's displayed channel stayed near 4.10 A, with a legacy-scaled value near 5.52 A, while the instrument's internal low-output current readback was approximately 0.012 A. Other channels showed offsets and quantized fluctuations.

This is evidence that the analog display/scaling path could not yet be treated as a calibrated absolute current readback in the tested low-current regime. Possible causes include scaling, channel mapping, offset, wiring, and measurement-chain behavior. The records do not establish that floating inputs or a specific resistor caused the discrepancy. Nor does the low-current test prove that the analog values become correct automatically at nominal output.

### 13.6 USB-capable update and final state

A subsequent offline package was prepared at:

```text
C:/dev/SuperVision_Telemetry/acq_focales_usb_20261117
```

Its module set and manifest included USB-aware Chroma handling and associated runtime/GUI changes. The presentation notes record offline checks of Python 3.4.4 compatibility, identity guards, unavailable-USB refusal, partial-enable rollback, and installer behavior. These checks were not rerun during preparation of this handoff.

The package was staged; nominal-current acceptance and completed installation were not established. The operator also noted that the borrowed USB connection had to be returned to another instrument, so permanent USB availability was a deployment dependency.

Shutdown included reverse-order equipment stops and an operator-requested three-minute cooling interval. The recorded General stop attempted all 17 frames but returned Chroma timeouts; PREMA and Chauffage stop receipts completed. A timeout on a powered-down supply and a failed readback are not proof of a physical output remaining on, but they also cannot certify physical shutdown. The operator subsequently resumed LabVIEW. The exact standalone cooling-stop completion was not verified by the receipt set summarized for the deck.

## 14. What the LLM did and what constrained it

The user-facing model designation for the presentation is **Codex 6.1 Extra High**. Local records identify `gpt-6.1-sol` with `xhigh` effort as the dominant setup in the main Acquisition chat. Historical records also contain earlier models and other effort levels; the whole project should not be attributed exclusively to one unchanged model configuration.

The assistant contributed diagram interpretation, code and adapter implementation, converter patches, fixtures, source comparisons, packaging, diagnostics, and technical documentation. Native LabVIEW views, pinned archives, independent numerical models, test receipts, instrument responses, and operator observations constrained those contributions.

The operator supplied installation knowledge, physically inspected panels and cabinets, restored water circulation, changed cables and ports, confirmed actual power states, and controlled commissioning decisions. This was an iterative engineering process with a physically present operator, rather than autonomous certification of the installation by an LLM.

Local historical `turn_context` counts were:

| Recorded model | Effort | Context records |
| --- | --- | ---: |
| `gpt-5.6-sol` | `xhigh` | 43 |
| `gpt-6-sol` | `xhigh` | 79 |
| `gpt-6.1-sol` | `xhigh` | 686 |
| `gpt-6.1-sol` | `high` | 35 |
| `gpt-6.1-sol` | `medium` | 1 |
| Total | — | 844 |

These are local recorded metadata, not independent attestation of backend routing. A context-record count is also not a token count or a count of distinct user tasks.

## 15. Chronology suitable for a presentation

| Date or period | Evidence-backed milestone | Limit on interpretation |
| --- | --- | --- |
| 21 September 2026 | First token-activity date in the analyzed main Acquisition record | Start of the available record, not necessarily first work on the laboratory installation |
| 28 September | Native Acquisition review, lifecycle/concurrent-loop reconstruction, and frame inventory | Native openings and indexing did not prove all runtime branches |
| 29–30 September | Counter requests, cross-computer NI6602 ownership, and cooling/state traces | Static saved-source findings; deployed byte identity required separate checking |
| 3 October | LVKit 0.8.6 qualification iterations, converter corrections, helper/numeric/array fixtures, and corpus triage | Bounded offline results, not whole-application conversion |
| 21 October | Unified VI/native telemetry candidate and explicit lifecycle-selected source contract | Candidate document records a not-yet-deployed stage |
| Late October–November | XP packaging, startup integration, real card ownership, telemetry/freshness debugging, RAM buffering, and staged equipment tests | Multiple versions and sessions; no single uninterrupted acceptance run |
| 17 November | Serial/USB Chroma diagnosis and completed low-output tests of all three supplies | Nominal-current acceptance remained pending |
| 20 November | Initial 20-slide project presentation and this technical handoff | Excluded from historical development metrics |

## 16. Development duration: what can actually be reported

The available accounting covers the main Acquisition chat, identified as:

```text
01a0c2db-3541-7e13-84fc-4f45a992b7c5
```

| Metric | Recorded value | Meaning |
| --- | ---: | --- |
| First token-activity date | 21 September 2026 | Beginning of the analyzed activity window |
| Last token-activity date in scope | 17 November 2026 | Cutoff used for the presentation |
| Elapsed calendar duration | 57 days | Date difference; approximately eight weeks |
| Distinct dates with token activity | 35 | UTC dates containing token-count events |
| Matched completed assistant-turn intervals | 626 | Matched `task_started` / `task_complete` records |
| Summed elapsed time of those intervals | 168.63894 h | Approximately 168.6 h, including tool execution and waits |

The interval scan excluded intervals longer than 12 hours. The resulting elapsed-turn sum is a record-derived measure, not CPU time, paid engineering time, or the operator's labor. Other chats, subagents, unmatched intervals, laboratory preparation, and undocumented work require separate accounting.

Recommended wording: **“The analyzed main Acquisition record spans 57 calendar days, with activity on 35 dates and approximately 169 hours of recorded completed assistant-turn elapsed time, including tools and waits.”**

Avoid: “The entire project took 169 person-hours” or “The complete migration was finished in eight weeks.”

## 17. Token usage: exact counters and correct interpretation

The token figures use the **last cumulative `token_count` event before 18 November**, rather than summing cumulative counters repeatedly. That event was timestamped `2026-11-17T09:34:37.477Z`.

| Field or derived quantity | Exact tokens | Rounded presentation value |
| --- | ---: | ---: |
| `input_tokens` | 5,645,765,062 | 5.646 B |
| `cached_input_tokens` | 5,556,143,232 | 5.556 B |
| New input: input minus cached input | 89,621,830 | 89.62 M |
| `output_tokens` | 12,386,146 | 12.39 M |
| `reasoning_output_tokens` | 5,035,084 | 5.04 M; a subset, not an additional category to add |
| `total_tokens` | 5,658,151,208 | 5.658 B processed-token traffic |
| New input plus output | 102,007,976 | 102.01 M |

The arithmetic is:

```text
New input = 5,645,765,062 - 5,556,143,232 = 89,621,830
Total = 5,645,765,062 + 12,386,146 = 5,658,151,208
New input + output = 89,621,830 + 12,386,146 = 102,007,976
Cached input / total ≈ 98.197%
```

The large total reflects cumulative processed context traffic with extensive cached input reuse. It is not 5.658 billion newly written or newly generated tokens. Repeated context contributes repeatedly to traffic even when cached. The phrase “tokens burned” should therefore be replaced with explicit categories in a technical presentation.

These counters provide no verified monetary cost. Billing depends on pricing, cache treatment, product terms, and accounting that were not established here. The record is chat-level; it must not be silently promoted to a complete project total, especially for other chats and agent activity whose inclusion has not been separately reconciled.

The source was a read-only scan of:

```text
C:/Users/elyse/.codex/sessions/2026/09/21/rollout-2026-09-21T09-25-41-01a0c2db-3541-7e13-84fc-4f45a992b7c5.jsonl
```

The raw rollout is private local project material, not a file that needs to be sent to the other chat. The aggregate values and method above are sufficient for presentation preparation. The cutoff excludes both presentation authoring and this handoff.

## 18. Established outcomes and unresolved boundaries

| Area | Supported result | Remaining boundary |
| --- | --- | --- |
| Native reconstruction | Indexed application structure, explicit lifecycle/concurrent loops, and selected wire-level contracts | Not all frames and failure paths proven |
| LVKit | Searchable extraction, draft generation, identified converter corrections, reproducible overlays/receipts | No complete automatic translation of Acquisition or SuperVision |
| Pure behavior | Multiple bounded helper, timing, coercion, and scaling contracts tested | No general native LabVIEW runtime-equivalence result |
| Python servers | Explicit controller/adapter ownership and selected real hardware commissioning | Full installation acceptance and all recovery cases incomplete |
| Telemetry | Source/freshness contracts, VI forwarding, selected native banks, and RAM test mode | 27-bank schema did not mean 27 native banks migrated |
| Synchronization | Separate Acquisition/SuperVision task maps and recovered NI6602 configuration semantics | End-to-end physical timing validation not established by offline tests |
| Camera | Identified source-to-display timing discrepancy and a discriminating test design | Root cause and verified 25 fps end-to-end acceptance unresolved |
| Chroma | Focale 3 serial-path issue constrained; clean USB identity; all three small-output tests completed | Exact RS-232 defect, permanent USB deployment, and nominal-current run pending |
| Analog current display | Discrepancy documented against instrument readback | Calibration, offset, and channel-chain diagnosis unresolved |
| Shutdown | Ordered stop attempts and readback/error receipts | Software completion and physical verification not interchangeable |

## 19. Recommended narrative for the final presentation

The strongest narrative is the movement from **visual reconstruction**, to **machine-readable extraction**, to **bounded verification**, to **operator-supervised hardware evidence**. Converter output and live hardware control belong to different proof stages. The failures are useful parts of the method because they show where plausible code diverged from original semantics and how the divergence was detected.

The existing deck uses the following 20-slide structure:

| Slide | Topic | Main evidence or message |
| --- | --- | --- |
| 1 | Migrating LabVIEW instrument control to Python servers | System and project scope |
| 2 | The ELYSE control system | Acquisition, SuperVision, and the migration objective |
| 3 | Hardware and software boundaries | XP drivers, 32-bit runtime, and Everest integration |
| 4 | Behavior hidden inside the diagrams | Concurrency, persistent state, physical effects |
| 5 | Screenshot reconstruction | Native navigation, wire tracing, explicit models |
| 6 | Native wires and ambiguous parser output | Counter/reference/error distinctions; source identity caveat |
| 7 | LVKit extraction and translation | Extract, translate, reconcile |
| 8 | Converter defects | Loop counter, properties, clusters, arrays |
| 9 | Independent qualification | Quantitative fixtures with bounded contracts |
| 10 | Corpus triage | Draft generation versus behavioral qualification |
| 11 | Python server responsibilities | Intent, controller, adapters, telemetry |
| 12 | Synchronization and ownership | Two NI6602 owners and lifecycle state |
| 13 | Telemetry semantics | Source, sequence, freshness, unavailable banks |
| 14 | Camera throughput | Nominal 25 fps versus reported approximately 9 fps |
| 15 | Staged commissioning | Power, preparation, readback, output, shutdown |
| 16 | Chroma diagnosis | Cable/port comparisons and USB result |
| 17 | Codex 6.1 Extra High workflow | LLM contributions constrained by engineering evidence |
| 18 | Development effort | 57 days, 35 dates, 168.6 recorded elapsed-turn hours |
| 19 | Token accounting | 5.658 B traffic; 98.2% cached; 102.01 M new input plus output |
| 20 | Outcomes and next validation | Established results and remaining commissioning |

For a broader audience, the converter defect examples can be reduced to two clear cases: a changing loop index replaced by zero, and numeric addition replaced by list concatenation. For a technical audience, retain the I32/U32 example, source fingerprints, and ownership protocol.

### Claims to avoid in the final deck

- “LVKit converted the complete installation automatically.”
- “All VI diagrams were manually verified.”
- “All 27 telemetry banks were migrated to native Python.”
- “Every stage used only Codex 6.1 Extra High.”
- “The project cost 5.658 billion new tokens.”
- “169 hours is total human effort.”
- “9 fps proves the Ethernet link is too slow.”
- “Green 220 V indicators prove cooling or heat removal.”
- “Focale 3's RS-232 electronics are conclusively defective.”
- “The 0.10 A limit means the measured test current was 0.10 A.”
- “The low-output test qualifies nominal operation.”
- “The staged USB package was deployed and accepted.”
- “A completed software stop or timeout proves the physical equipment state.”

### Specific caution about existing screenshots

The screenshot on the counter-helper slide is from SuperVision. It illustrates property/reference topology, but that saved helper lacks the explicit iteration-limit branch found in the original Acquisition writer. When revising the deck, annotate this difference or use a hash-matched Acquisition capture for the loop-limit claim. The graph image should not be allowed to imply source identity that the report explicitly disclaims.

## 20. Visual material available locally

These are actual saved native screenshots, not reconstructed drawings:

| Asset | Suggested use |
| --- | --- |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/0_SUP_ELYSE_block_diagram_initial_full.png` | Cover or graphical-program complexity |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/0_SUP_ELYSE_front_panel_full.png` | Installation/operator context |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/0_SUP_ELYSE_outer_frame_2_event_case_05_full.png` | Manual case/sequence navigation |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/1_SUP_WRITE_NI6602_block_diagram_full.png` | Counter-helper property/reference topology; crop whitespace and preserve the source distinction above |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/0_SUP_ELYSE_outer_frame_2_camera_sequence_frame_08_full.png` | Camera-containing diagram and scheduling context |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/2_SUP_marche_defaut_VIDE_block_diagram_full.png` | Boolean helper qualification |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/2_SUP_Graph_Radioprot_outer_true_state_0_default_lower_true_full.png` | Default-selector discrepancy |
| `C:/dev/pyconlyse/Supervision/analysis/screenshots/2_SUP_Graph_Radioprot_outer_false_full.png` | Empty-case/persistent-state example |

Paths refer to this workstation. Another chat without filesystem access should use this document's factual account and request only the particular visual assets needed. Full screenshots may contain unused canvas; crop for readability without removing the evidence necessary to identify the active frame or relevant wiring.

## 21. Primary local evidence and how to use it

### A. Source reconstruction and synchronization

| Reference | Content |
| --- | --- |
| [Native review and Python transfer boundary](C:/dev/pyconlyse/docs/ELYSE_ACQ_NATIVE_REVIEW_AND_PYTHON_TRANSFER_2026-09-28.md) | Original LLB identity, lifecycle, concurrent loops, frame counts, native/static distinction, open parity questions |
| [NI6602 counter request audit](C:/dev/pyconlyse/docs/ELYSE_ACQ_NI6602_COUNTER_REQUEST_AUDIT_2026-09-29.md) | Acquisition selector, task, and timing argument proof |
| [NI6602 ownership across both applications](C:/dev/pyconlyse/docs/ELYSE_SUP_ACQ_NI6602_OWNERSHIP_2026-09-30.md) | Separate owners, selectors 1–32, and different wait boundaries |
| [Cooling/modulator static trace](C:/dev/pyconlyse/docs/ELYSE_COOLING_MODULATOR_STATIC_STATE_TRACE_2026-09-30.md) | Saved-source state relationships; not a live physical diagnosis |
| [Cooling alarm policy](C:/dev/pyconlyse/docs/ELYSE_COOLING_ALARM_POLICY_2026-10-21.md) | Historical policy context; check version before treating it as installed behavior |

### B. LVKit qualification

| Reference | Content |
| --- | --- |
| [Initial Acquisition helper qualification](C:/dev/pyconlyse/docs/ELYSE_ACQ_LVKIT_QUALIFICATION_2026-10-03.md) | Two comparison helpers, 464 fixtures, source hashes, early rejected writer |
| [Loop and Property Node upgrade](C:/dev/pyconlyse/docs/ELYSE_ACQ_LVKIT_COUNTER_UPGRADE_2026-10-03.md) | Counter and property fixes, 23 traces, whole-writer error boundary |
| [Numeric coercion](C:/dev/pyconlyse/docs/ELYSE_ACQ_LVKIT_NUMERIC_COERCION_2026-10-03.md) | DBL/I32/U32 semantics, 4,143 paired fixtures, correction of the manual shortcut |
| [Array arithmetic](C:/dev/pyconlyse/docs/ELYSE_ACQ_LVKIT_ARRAY_ARITHMETIC_2026-10-03.md) | Ten-element addition, 2,068 bank fixtures, frozen shared fingerprint, regression and corpus distinctions |
| [Cross-project LVKit iteration](C:/dev/pyconlyse/docs/ELYSE_CONTROL_LVKIT_ITERATION_2026-10-03.md) | SuperVision vacuum, TRANCON logarithm, corpus triage, default/tunnel/persistence findings |

The frozen array/shared-parser receipt is under `C:/dev/pyconlyse/legacy/xp_acq_agent/data/converter_qualification/20261003_understood_acq_shared_parser/`. Its source fingerprint is `4A0228B789D5AF0123C841667D30CA33F282BD9BB27F59F7114F4344A684FC27`. This fingerprint identifies that historical build; it should not be assigned to arbitrary current converter changes.

### C. Architecture and telemetry

| Reference | Content |
| --- | --- |
| [Acquisition server architecture](C:/dev/pyconlyse/docs/ELYSE_ACQ_SERVER_ARCHITECTURE.md) | Early simulation-stage responsibility split; do not present its simulation-only status as a description of all later commissioning |
| [Dual-mode telemetry candidate](C:/dev/pyconlyse/docs/ELYSE_DUAL_MODE_TELEMETRY_2026-10-21.rst) | One-process source selection, 27-bank contract, 12 native/15 unavailable candidate boundary, source/freshness rules |
| `C:/dev/ELYSE-ACQ-telemetry/2026-10-21/DUAL_MODE_RELEASE_STATUS.json` | Historical candidate release/deployment boundary referenced by the telemetry report |

### D. Hardware diagnostic receipts

All of the following are under `C:/dev/SuperVision_Telemetry/acq_focales_staged_20261109/diagnostics/`:

| File | Relevant evidence |
| --- | --- |
| `xp_focale3_port4_20261117T082347Z.json` | Corrupted Focale 3 identity responses through port 4 |
| `xp_focales_cable_swap_20261117T083031Z.json` | Focale 2/Focale 3 comparison after cable swap |
| `xp_focale3_usb_20261117T090336Z.json` | Three clean USB identity replies and exact USB resource |
| `xp_focales_low_current_telemetry_20261117T091600Z.json` | Completed three-supply low-output test, readbacks, final OFF, restored setpoints, analog telemetry snapshots |

The earlier `xp_focales_low_current_telemetry_20261117T091241Z.json` is not the completed acceptance receipt. The first run stopped before pulses because it used the wrong telemetry endpoint; the corrected run above used the intended snapshot path. Preserve that distinction when selecting screenshots or numbers.

The staged USB update manifest is `C:/dev/SuperVision_Telemetry/acq_focales_usb_20261117/manifest.json`. A manifest proves packaged module identity, not installation or hardware acceptance.

## 22. Handoff instructions for the next presentation-authoring chat

Use this document as a technical evidence brief. The final presentation can simplify terminology and visual density, but should retain four boundaries:

1. **Reconstructed versus inferred behavior:** native wires and pinned graphs have stronger identity than a filename or caption.
2. **Generated versus qualified code:** parsing, drafting, compilation, bounded differential tests, and real hardware acceptance are different milestones.
3. **Reported versus measured performance:** nominal camera rate, observed display rate, elapsed chat time, and cumulative token counters estimate different quantities.
4. **Prepared versus deployed software:** staged USB support and offline tests do not establish a completed live handover.

The narrative can state that the work demonstrated a practical migration process for selected legacy control paths and exposed the engineering boundaries that an automatic converter or LLM alone could miss. It should leave complete installation parity, remaining native telemetry, camera cadence, analog calibration, and nominal Focales commissioning explicitly open.
