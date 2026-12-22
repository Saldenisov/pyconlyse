PyConlyse reliability review and implementation plan for Sol 6.2
================================================================

9 December 2026 | Engineering handoff

Start with three failure modes. A delayed command receipt can reverse an operator-visible result. A treatment queue can report that it is running after its worker has died. An ordinary project-history update can make the entire VD2 manifest unreadable. Each was reproduced using application code and synthetic inputs. They warrant fixes before a transport rewrite or a broad refactor.

Scope and baseline
------------------

The audit traced operator commands from Flask to the XP client, telemetry from relay to browser, Tango discovery, camera delivery, treatment execution, and VD2 data publication. It used fake transports, loopback and temporary files. Live installation performance, driver behaviour on real equipment, and the full repository test suite were outside this audit. The probes do not establish the cause of a specific past laboratory outage.

* Reference source was the remote default branch, ``origin/master`` at ``0ff373bd1fb4bb0c56c197d75997a7d588e51a12``. Tests ran against files exported from that object using ``pyconlyse312``. ``origin/develop`` was ``6805a1c6ea864a4e64999ffc855800b39c34be7e``.
* The active checkout was ``514ce0f6b85e4f7f4d96e0f02cc15e3172bcf062``, 14 commits behind its tracking branch, with local work. Its command route already contains inline approval and timing changes. Reconcile those edits before changing the route. The reviewed treatment queue, discovery service, camera broker and paired HDF5 writer matched the reference in that checkout.
* Existing engineering contracts are in ``docs/refactoring/CONTRACTS.md``, ``TEST_MATRIX.md``, ``HARDWARE_LIFECYCLE.md`` and ``DEPLOYMENT_RUNBOOK.md`` in the same directory. This plan specifies the failures, regression tests and release criteria to add.

Findings and evidence
---------------------

1. **Command history can move backwards.** In ``web/backend/acq_control_api.py``, ``_history`` checks command ID, session and operation, then unconditionally updates the stored outcome. Submission independently writes its response. Using the existing Flask command fixture and a fake proxy, one command was submitted. Two subsequent GETs supplied correctly identified results in the order ``COMPLETED``, ``QUEUED``. The API returned ``COMPLETED``, then ``QUEUED``. This proves an incorrect history with one fake dispatch. It does not show a second actuation.

2. **Remote preflight holds the SQLite command writer lock.** In the reference ``post_command``, ``BEGIN IMMEDIATE`` precedes both the unresolved-command scan and ``read_view()``. A second connection trying ``BEGIN IMMEDIATE`` with zero wait inside the fake preflight read got ``database is locked``. The route also parses the entire command history to find an unresolved receipt in one session. The connection timeout is three seconds. Lock overlap is proven. Its contribution to multi-second web latency on Everest is unmeasured.

3. **Treatment enqueue can fail visibly and succeed in memory.** In ``web/backend/treatment_queue_store.py``, ``enqueue_batch`` reserves outputs and appends jobs before ``_persist_locked`` succeeds. A repository that raised ``OSError`` on save left one pending job. Retrying the identical output produced ``ValueError: Output path is already reserved by an active queue or save operation``. ``remove_queued`` has the inverse mutation order. ``treatment_api.py`` constructs this store with a repository. Treatment metadata has a different persistence contract from machine telemetry.

4. **A dead treatment worker can leave the queue marked as running.** Refusing ``Thread.start()`` left ``snapshot()["running"] == True`` and the next ``start()`` returned ``False``. In a separate two-job probe, a fake executor returned ``None``. The first job was marked ``completed`` before result handling raised ``AttributeError``. The second stayed ``queued`` and restart returned ``False``. The standard tests also generated an unhandled thread warning. One fixture exits with a callback that returns ``None`` and releases it without joining the worker. A late warning can appear against a subsequent test.

5. **VD2 can publish a manifest its own reader rejects.** ``web/backend/vd2_project_manifest.py`` limits reads to 8 MiB. ``_write`` flushes a temporary file and atomically replaces the old file without applying the same size check. A valid synthetic manifest of 8,388,559 bytes accepted an ordinary call to ``record_project_treatment``. The resulting 8,388,891-byte file failed its next ``load_manifest`` with ``VD2 manifest exceeds 8 MiB``. The update reported success and the result file still existed. Atomic replacement alone cannot guarantee a readable project history.

6. **A partial paired frame can leave unequal HDF5 dataset lengths.** ``PairedRecording.append`` in ``web/backend/vd2_paired_storage.py`` advances four datasets separately. After one valid synthetic frame, an injected error at the second frame's sequence resize left lengths ``[2, 1, 1, 1]`` for ``raw_data``, ``camera_sequence``, ``camera_timestamp_ms`` and ``beam_on``. The stored frame count was 1 after closing and reopening the file. This proves a partial tail in that fault case. Whether all downstream readers correctly respect the committed count remains to be tested.

7. **Tango discovery can amplify a fault or retain stale data.** Six simultaneous cold requests to ``DeviceSnapshotService.get_snapshot`` for the same key caused six fake Tango database scans. Rolling the injected clock back from 100 to 40 returned a cached snapshot with age −60 seconds. A failed thread start left ``schedule_refresh`` refusing the next attempt. The same failure left ``start_monitor`` refusing the next start. This is the general device-list cache, a separate path from the Acquisition watchdog.

8. **Video startup has a failure that persists for the process lifetime.** ``CameraFrameBroker.start`` in ``web/backend/acq_camera_broker.py`` assigns the thread before starting it. After an injected start error a second call made no attempt to start a worker. Separately, ``_run`` selects polling if initial event-source attachment fails and has no path back to push during that polling run. The pump in ``acq_telemetry_api.subscribe_camera_frames`` already reconnects after a successful initial attachment. Keep these cases distinct. Neither result measures the live camera rate.

9. **Relay identity capacity is an availability boundary.** ``TelemetrySinkStore.accept`` in ``DeviceServers/control/elyse_acq/telemetry_sink.py`` deliberately retains relay identities to reject replay. With defaults, 64 fresh fixture outboxes were accepted. The 65th was refused with ``telemetry relay session capacity reached`` while the receiver still answered status queries. The XP outbox in ``legacy/xp_acq_agent/elyse_agent/telemetry_relay.py`` separately rejects new publications at 1,000 pending entries or 16,777,216 bytes by default. Capacity refusal is intentional. There is no evidence that a past outage reached either bound.

10. **A clean checkout lacks required inputs and a cooling test exercises a retired contract.** Node resolution failed with ``MODULE_NOT_FOUND`` for ``elyseControlPanels.json`` and ``elyseSupervisionHeader.json``. They are imported by tracked frontend code and match the global ``*.json`` ignore rule. The local generators are untracked. Collecting ``tests/unit/test_acq_telemetry_ram_buffer.py`` failed with ``ModuleNotFoundError: No module named 'tools'``. The test imports a local, untracked RAM-buffer module. Separately, ``test_xp_runtime_source_never_falls_back_to_labview`` expects HTTP 200 from a legacy runtime selection, while ``get_cooling_safety`` explicitly rejects that selection with 503.

Priority and first delivery
---------------------------

* **First merge queue.** Establish the clean build (PR 0), then fix receipt regression (PR 1), treatment persistence and worker cleanup (PR 3), and the VD2 manifest limit (first half of PR 4). Each already has a deterministic failure and an operator-visible or scientific-data consequence.
* **Next merge queue.** Shorten the command transaction (PR 2), validate partial HDF5 files (second half of PR 4), and fix discovery recovery (PR 5). Run these against both successful and failing workloads.
* **Operational qualification.** For telemetry and video (PRs 6–7), ship diagnosis and recovery tests first. Make a change to session turnover, camera transport or source selection only when the corresponding failure is confirmed in the relevant configuration. Use PR 8 to qualify the combined changes.

Implementation sequence
-----------------------

Start with PR 0 to establish reproducibility. PRs 1, 3, 4 and 5 can proceed independently from that baseline. PR 2 follows PR 1 because both change the command journal. PRs 6 and 7 share telemetry fixtures. PR 8 integrates the results. Land the manifest size guard separately from longer HDF5 recovery work. Each PR should contain its failing characterization, minimal change, acceptance evidence and rollback note.

PR 0 — Make the reviewed release reproducible
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

* Establish the maintained branch and deployed build independently. Record hashes for web, Tango and XP components. Compare the local command path against the reference by symbol. Preserve local changes when creating the integration branch.
* Trace the imports in ``SupervisionControlPanels.js`` and ``SupervisionHeader.js``. Their generators depend on a pinned LabVIEW source receipt through ``tools/export_sup_live_display_map.py``. Determine which source assets may be distributed. Ship the reviewed maps or a reproducible generation step with its complete inputs. Narrow ignore exceptions to named files. Verify contents against the source identity and existing field bindings.
* Restore the specific RAM-buffer implementation or declare its owning versioned package as a dependency. Inventory other required ``tools.*`` imports in the maintained software lane. Keep failed imports visible.
* Inventory the SuperVision VI bridge separately. A local sibling directory, ``C:/dev/SuperVision_VI_Bridge_20261124/server/elyse_agent``, contains ``supervision_vi_transport.py`` and ``supervision_vi_worker.py``. Those filenames are absent from this Git reference. Establish their canonical source, build ID, compatible XP Python version, LabVIEW runtime and launcher, and parity with the deployed artifact. Keep operator secrets and machine-specific runtime state out of the bundle.
* **Exit.** A second checkout can collect the RAM-buffer tests, run the two panel tests and produce a production frontend build using only declared inputs. Compare artifact input hashes twice. A release manifest identifies each component and the source of every external dependency. Verify XP syntax/import compatibility in the actual supported interpreter before lab qualification.

PR 1 — Preserve the strongest known command result
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit** ``web/backend/acq_control_api.py``, principally ``_history``, ``post_command`` and the local ``dispatch_authorized_command`` variant. Check ``supervision_vi_command_client.py`` and extend ``tests/web/test_acq_control_api.py`` and ``test_acq_control_pipeline.py``.

1. Define the allowed transitions for each backend. Native progress may go from ``QUEUED`` through ``EXECUTING`` to ``COMPLETED`` or skip intermediate observations. VI ``DISPATCHED`` confirms delivery to the handler. Preserve ``hardware_acknowledged=False``. An ambiguous send stays ``INDETERMINATE`` until matching evidence resolves it.
2. Route POST results and polled XP receipts through the same atomic conditional journal update. An older response cannot overwrite a later terminal observation. Preserve rejection metadata, including a proven ``dispatch_attempted=False``. If terminal sources disagree, retain the established result and expose the conflict for inspection.
3. Preserve the command ID, boot/session, operation, expected revision, capability, approval and lease checks. Keep identical-ID requests idempotent and reject reused IDs with different intent. A lost write reply must never trigger automatic replay.
4. Test late ``QUEUED`` after ``COMPLETED``, older POST after terminal GET, simultaneous pollers, skipped intermediate states, a new boot reusing an old revision, a mismatched receipt and an ambiguous send resolved after restart. Assert both stored state and fake dispatch count.

**Exit.** The reproduced sequence returns ``COMPLETED`` on both GETs. Lost-reply and duplicate-browser cases dispatch at most once. Browser reload retains the result and distinguishes delivery from measured equipment state.

PR 2 — Remove remote latency from the command journal transaction
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit** the journal and dispatch paths in ``web/backend/acq_control_api.py``. Measure time spent in approval, lock wait, local SQL, remote preflight, submission, receipt storage and browser update as separate spans. Reuse local timing changes where present.

* Move remote preflight outside the write transaction. Inside a short transaction, recheck command identity and the unresolved-session rule, then durably reserve the intent. Immediately before execution, retain the target-side session, capability, revision and lease validation. An old click cannot acquire new meaning after the target context changes.
* Replace the full JSON table scan with indexed session and outcome fields, or an equivalent compact unresolved-intent index. Add a migration for the current three-column table. Backfill existing rows transactionally. Exercise old and new database copies, a failed migration, concurrent starts, and the previous release reopening the result. The old literal ``INSERT INTO commands VALUES (?,?,?)`` makes adding columns a concrete rollback concern.
* Distinguish database failure before dispatch from final receipt persistence failure after dispatch. If reservation fails, dispatch count must be zero. After dispatch, preserve the ambiguous reservation for later reconciliation. Return a correlated result when sufficient validated identity exists. Preserve the existing narrowly scoped stop rules.
* Benchmark with 0, 10,000 and 100,000 synthetic receipts. Deliberately pause preflight for 500 ms. A second connection must still acquire a local write transaction during that pause. Use the same workload before and after the change.
* **Exit.** PR 1 duplicate and unknown-outcome tests stay green. Lock acquisition no longer waits for the injected remote stall. Record p50/p95. Distinguish command acceptance, VI handling and telemetry confirmation in the timing output.

PR 3 — Make treatment queue transitions durable and recoverable
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit** ``web/backend/treatment_queue_store.py``, ``treatment_state_repository.py`` and, where needed, ``treatment_api_queue_execution.py``. Extend ``tests/unit/test_treatment_queue_store.py``.

1. Stage the candidate session snapshot, discarded count and output reservations as one transition. Commit durable state before exposing it, or roll back all affected structures on a known failed write. Test batch admission, removal and terminal pruning. Preserve normalized output-path collisions across sessions.
2. Clean up the exact worker owning a session on launch failure and unexpected exit. Coordinate exit with concurrent enqueue/start so an old worker cannot remove its replacement or leave work falsely marked as draining. Validate the executor result before publishing a completed state.
3. Distinguish failure before execution, during processing, after an output exists and after result commit. Reconcile available output identity before releasing a reservation or offering retry when completion is ambiguous. Preserve the existing explicit restart handling of interrupted jobs.
4. Join workers in the tests that create them. Validate the callback contract and fail the lane on unhandled thread exceptions. Inject repository failure at each save boundary, malformed executor results, thread launch refusal and two sessions racing for the same output. Verify the API response, in-memory snapshot, reopened repository and output file separately.

**Exit.** Failed admission leaves zero new jobs and no leaked reservation. A failed worker cannot leave ``running=True`` after exit. Existing jobs and output evidence remain inspectable. Repeating the queue suite 20 times produces zero unhandled thread exceptions.

PR 4 — Keep VD2 history and recordings readable after failed writes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit** ``web/backend/vd2_project_manifest.py``, ``vd2_paired_storage.py`` and ``vd2_paired_acquisition.py``. Extend ``tests/web/test_vd2_paired_acquisition.py`` and the manifest tests.

* **Manifest, first patch.** Validate the actual serialized UTF-8 bytes against the reader's limit before replacement. Share the size constant. Preserve the last readable file and report the failed history update. Test exactly at the boundary, one byte over, and non-ASCII names. If larger histories are required, introduce a versioned representation with a reader and migration. Supply read-only diagnosis or explicit recovery for existing oversized files.
* **HDF5, second patch.** Define the valid frame prefix using the frame-count marker and the minimum of all required dataset lengths. Check dtype, geometry, sequence and role consistency before publishing a completed artifact or feeding analysis. Preserve the original file with an inconsistent tail and mark it interrupted or failed. Recover into a separate artifact if requested. Distinguish a physically unreadable HDF5 file from a readable one with a partial tail.
* Inject failures after each resize, assignment, metadata update and flush, and during finalization and manifest publication. Exercise both capture paths in the paired acquisition service. Include a child process that exits between capture and finalization, an old completed file, odd frame counts, and a project with an external Bruit reference. Only declared complete pairs can contribute to analysis. Inventory whether two processes can write one manifest. Its current ``RLock`` coordinates one interpreter.
* **Exit.** No successful update produces a manifest the same release rejects. After every injected recording fault the reported frame and pair counts agree with the verified prefix, ambiguous data is visibly incomplete, and previously valid files still open. Record HDF5, manifest and optional export outcomes separately.

PR 5 — Coalesce Tango discovery and make workers restartable
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit** ``web/backend/device_snapshot_service.py`` and its ``device_api.py`` integration. Extend ``tests/web/test_device_snapshot_service.py``.

1. Use one in-flight result per discovery key across cold reads, forced refresh and background refresh. Keep keys with different probe/filter flags independent. Bound follower wait and propagate leader exceptions. Preserve the stale-while-refresh behaviour requested by callers. ``acq_telemetry_api.read_live_snapshot`` already demonstrates a shared future with cleanup.
2. Measure TTL and reported age with a monotonic clock. Stamp completed observations consistently. If a separate UTC timestamp is needed for display, keep it out of TTL arithmetic. Retain the HTTP response schema.
3. Validate parameters before setting monitor state. Handle thread-construction and start failure. Add bounded stop/join for the warmer and a retryable lifecycle. Release the cache lock before waiting for Tango or a worker to exit.
4. Use a barrier and a blocking fake database to assert exactly one scan for six equal cold requests. Test 32 followers, leader failure, a slow probe, two keys, wall-clock jumps in both directions, failed start followed by recovery, and application teardown.

**Exit.** One scan per in-flight key, bounded wait, no negative age and no permanent busy/started marker.

PR 6 — Diagnose telemetry outages without making old data look current
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit or instrument** ``legacy/xp_acq_agent/elyse_agent/telemetry_relay.py``, ``DeviceServers/control/elyse_acq/telemetry_sink.py`` and ``control_client.py`` in that package, ``web/backend/acq_telemetry_api.py`` and ``web/frontend/src/useAcquisitionTelemetry.js``.

* Follow one synthetic publication through XP enqueue, relay send/ack, Everest receipt, Tango read, HTTP and UI. Carry the available producer session, sequence and receiver session. Record monotonic elapsed time within each process and UTC for correlation. Repeating an old sequence must not refresh progress. A new boot can legitimately start at a lower sequence. Keep source-clock corrections distinct from transport age and per-bank errors.
* Surface bounded in-memory counts for relay sessions used/limit, rejected identities, queue entries/bytes, oldest age, duplicates and last accepted sequence. When capacity is reached, identify the exact stage and reason in status. Preserve replay protection. Define bounded authenticated session turnover or explicit receiver recovery before introducing eviction. Test late packets from retired sessions after turnover.
* Preserve ordered telemetry delivery and latest-only video as separate policies. The XP state outbox rejects new publications at capacity and authenticates a matching ACK before dequeue. User-selected RAM-only telemetry must not start a spool or database writer under load. Explicit command receipts and scientific artifacts have separate persistence contracts.
* Resolve the cooling API contract mismatch from finding 10. Add tests for supported source aliases, rejected retired source, stale/missing data, unmigrated banks and an unavailable journal. Confirm cooling-data provenance under ``federated_orchestrators``. The route derives its display source from a two-way choice. Base a mapping change on the producer contract. Keep circuit observations, lost surveillance and confirmed process faults distinguishable.
* Exercise a clock step of ±1 hour with continuing sequence, a frozen source with healthy HTTP, repeated frames, source/receiver restarts, relay capacity, byte-limit overflow and recovery after interruption. Check what the operator sees in every case. A reconnected socket cannot make an old measurement current.
* **Exit.** Each simulated outage has an attributable cause and current age. No stale or missing value becomes a healthy zero. Under RAM-only policy the test records zero telemetry archive writes. Assert the existing 2-second freshness boundary against the selected contract before considering threshold changes.

PR 7 — Recover video delivery and measure where frames are lost
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Edit or instrument** ``web/backend/acq_camera_broker.py``, ``supervision_camera_setup.py``, ``acq_telemetry_api.py``, ``web/frontend/src/components/AcquisitionVideo.js`` and ``tests/web/test_acq_video_read_only.py``.

* Make broker start failure retryable. Expose worker lifecycle and make close bounded and idempotent. Verify that services partially started by ``configure_supervision_camera`` are cleaned up or reused correctly on retry.
* If push is unavailable at startup, retain useful polling and periodically retry push with bounded backoff. Transfer ownership once. After a successful attachment let the existing event pump own reconnects. Test late feed startup, producer exit, partial record, duplicate frame, slow subscriber and close during connect/read.
* Feed a sequence-stamped synthetic stream. Count frames produced, received on XP, received on Everest, enqueued/dropped, decoded and actually drawn. Measure elapsed time at each stage using a local monotonic clock. Avoid subtracting unsynchronized host clocks. Track bounded queue depth and full-field preview geometry. The broker already has an eight-event queue and latest-per-channel storage.
* Benchmark 10, 15 and 25 frames/s for 60 seconds each, with one browser and then a slow second subscriber. Compare analysis disabled/enabled separately. Verify CPU, dropped frames and age of the latest displayed frame. A synthetic producer at 25 frames/s does not prove that the real VI captures at that rate.
* **Exit.** The broker recovers without process restart after a failed first attachment. A slow client cannot cause growing frame latency. Record command latency while the video fixture is active. Report observed rates by stage and reconcile counts over the window, allowing for frames still in flight. Set the live rendering target after this baseline.

PR 8 — Qualify the integrated release and rollback
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

* Add a fake-device lifecycle sequence using ``DeviceServers/control/elyse_acq/DS_AcqTelemetry.py`` and ``DeviceServers/experiments/DS_VD2.py`` as representative owners. Inject failure after a partial initialization, a late reader exit, and a timed-out release. Exercise initialize–stop–initialize twice. Track live workers, listener ownership and acquired/released handles. A failed release must remain visible and a replacement must not open the same resource. Test passive monitoring with unreachable transport and with power unavailable. It must not issue an equipment start. The Acquisition telemetry server already retains ownership when a worker fails to join; preserve that behaviour.
* Run the focused software tests below and the full repository software gate in ``TEST_MATRIX.md`` from a new checkout. Run a production frontend build. Record failures against the same base. Reject unhandled worker exceptions, fixtures that leak active workers, unreadable artifacts and silent command-state regressions.
* Run a 30-minute synthetic soak with camera traffic, telemetry, concurrent read-only browsers, synthetic commands against a fake handler and treatment work on a temporary filesystem. During the run restart the fake receiver, step UTC, interrupt a reply, refuse a filesystem write and restart the web process. Track worker count, queue length and bytes, stale age, frame drop counts, worst request duration and dispatches per intent. Collect a baseline and repeat with identical input.
* Exercise old and new data formats and the mixed-version deployment order. Restore the last release against a copy of the migrated command database and a completed VD2 project. Verify that no ambiguous command is resubmitted and no scientific artifact is overwritten on rollback.
* Deliver a build and compatibility manifest, test output with fixture conditions, and an operator note describing stale telemetry, an ambiguous command receipt and an interrupted recording. Use the existing deployment runbook for separately commissioned lab checks. Real XP/VI compatibility and camera throughput remain separate acceptance items.

Reproduction commands and results
---------------------------------

Run these commands from the reference checkout in the ``pyconlyse312`` environment. The selected suites use the repository network guard. The telemetry sink test includes local loopback.

.. code-block:: powershell

   python -m pytest --deny-network -q -o addopts= --tb=short tests/web/test_device_snapshot_service.py tests/unit/test_treatment_queue_store.py tests/unit/test_treatment_manifest.py tests/web/test_elyse_supervision_saved_dispatch.py tests/device_servers/control/test_elyse_acq_vi_timeout_dispatch.py
   python -m pytest --deny-network -q -o addopts= --tb=line tests/web/test_acq_control_api.py tests/web/test_acq_telemetry_api.py tests/web/test_acq_video_read_only.py tests/unit/test_acq_telemetry_sink.py
   python -m pytest --deny-network -q -o addopts= --tb=line -W error::pytest.PytestUnhandledThreadExceptionWarning tests/unit/test_treatment_queue_store.py
   python -m pytest --deny-network -q -o addopts= --collect-only --tb=line tests/unit/test_acq_telemetry_ram_buffer.py

Results in command order:

1. **39 passed, 2 warnings.** One was an unhandled queue-worker exception. The other was a pytest module-rewrite warning.
2. **56 passed, 1 failed.** The retired cooling-source test expected 200 and received 503.
3. **12 passed, 1 failed.** Promoting only unhandled thread exceptions to errors exposed the queue-suite failure.
4. **Collection failed.** The tracked RAM-buffer test could not import ``tools.acq_telemetry_ram_buffer``.

Two additional temporary Flask probes demonstrated the receipt regression and the SQLite lock during remote preflight. Independent fake-clock, thread-failure, queue, relay, Node-resolution and temporary-file probes produced the values in findings 3–10. These outcomes describe behaviour under the stated inputs.

Handoff to Sol 6.2
------------------

Begin with the clean-build inventory and the failing tests. Turn each reproduced failure into a permanent test at its public boundary before changing the implementation. For each PR record the base revision, minimal reproduction, changed contract if any, focused test output, retained old-format coverage and rollback result. Prioritize command history, treatment durability and readable scientific data. Defer performance rewrites until stage measurements identify a bottleneck.
