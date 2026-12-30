import { GuideEntry } from './lab/Practice';

export function PreparationGuide() {
  return <section id="help-prepare" aria-labelledby="help-prepare-title">
    <h2 id="help-prepare-title">Prepare Experiment</h2>
    <div id="prepare-select">
      <h3>Choose the instrument</h3>
      <GuideEntry title="Prepare, open controls or unprepare?" open>
        <p>Check the experiment name next to the button. <strong>Prepare V0</strong> starts the direct-line checks.
          <strong> Prepare VD2</strong> opens a choice of camera configurations. Follow the stage list until preparation
          completes. <strong>Open controls</strong> takes you to the workspace without running those checks.</p>
        <p>After recording and saving finish, use <strong>Unprepare</strong> for the selected experiment.
          <strong> START ELYSE</strong> and <strong>STOP ELYSE</strong> are separate accelerator operations for
          SuperVision operators.</p>
        <div className="experiment-help-links">
          <a data-help="View illustrated VD2 preparation checks."
            href="#vd2-start">VD2 startup with screenshots</a><a data-help="View illustrated V0 preparation checks."
            href="#v0-start">V0 startup with screenshots</a>
          <a data-help="Review VD2 shutdown and retained supplies."
            href="#vd2-stop">Stop VD2</a><a data-help="Review the V0 shutdown sequence and checks."
            href="#v0-stop">Stop V0</a>
        </div>
      </GuideEntry>
      <GuideEntry id="prepare-failed" title="A previous operation failed or the progress bar appears stuck">
        <p>Check the experiment, operation and timestamp first. Expand the failed stage and note the first
          device error. A previous failure can remain visible after a page reload. If the current operation
          is still running or its status is unknown, check its progress before submitting another request.</p>
        <p><a data-help="Find recovery instructions for VD2 preparation faults."
          href="#vd2-faults">VD2 troubleshooting</a> · <a data-help="Find recovery instructions for V0 preparation faults."
          href="#v0-faults">V0 troubleshooting</a></p>
      </GuideEntry>
    </div>
  </section>;
}

export function RecordingReference() {
  return <>
    <div id="vd2-fluorescence">
      <h3>Fluorescence at 5 Hz</h3>
      <GuideEntry id="vd2-fluo-record" title="Record fluorescence and subtract the dark background" open>
        <ol>
          <li>In <strong>Acquisition</strong>, select <strong>Fluorescence</strong>. Check the project folder,
            sample name and stage readback. The recording panel reports whether the camera is ready.</li>
          <li>Enter the number of signal frames in <strong>Integrations</strong>. With <strong>Measure Bruit</strong>
            selected, set <strong>Bruit frames</strong> separately. For example, 50 integrations and 10 Bruit
            frames give one mean of 50 signal frames and one mean of 10 dark frames.</li>
          <li>Click <strong>Do Measurement</strong> once. Check the sample and background shown in each prompt.
            Confirm physical conditions only after they have been verified by the operator. Wait for saving
            and treatment to finish.</li>
          <li>Choose <strong>Open fluorescence DAT in Data Treatment</strong> to review the corrected map.
            Its values are in counts. Each pixel is the mean signal minus the mean Bruit.
            Keep the H5 and the referenced background for later checks.</li>
        </ol>
      </GuideEntry>
      <GuideEntry id="vd2-fluo-bruit" title="No matching project Bruit. Select Measure Bruit.">
        <p>Clearing <strong>Measure Bruit</strong> requests a compatible completed background from this project.
          Check the gain, time range, gate mode, grating and wavelength against the saved background.
          If no match is available, select <strong>Measure Bruit</strong> and enter a new frame count.</p>
      </GuideEntry>
    </div>
    <div id="vd2-photodiode">
      <h3>WaveSurfer and photodiode data</h3>
      <GuideEntry id="vd2-photodiode-check" title="Choose a photodiode mode for a 10 Hz flash recording">
        <p>In <strong>Acquisition</strong>, find <strong>Photodiode</strong> in the paired recording panel.
          C1 records the DG645 E timing signal. C2 records the lamp intensity at the photodiode.</p>
        <dl className="experiment-help-options">
          <dt>Off</dt><dd>Record the camera data without requesting oscilloscope traces.</dd>
          <dt>Auto</dt><dd>Save synchronized traces when available. Coverage may be incomplete.</dd>
          <dt>Required · save C1 + C2</dt><dd>Require synchronized traces for later analysis. A scope error stops capture.</dd>
          <dt>Required · save + 2D correction</dt><dd>Also require a matching air calibration for the correction.</dd>
        </dl>
        <p>Compare the C1 + C2 count with the recorded camera frame count. One pair has two frames.
          For 100 complete pairs the full trace count is 200. If coverage is lower, note the scope status
          before interpreting the corrected data.</p>
      </GuideEntry>
    </div>
  </>;
}

export function ElyseGuide() {
  return <section id="help-elyse" aria-labelledby="help-elyse-title">
    <h2 id="help-elyse-title">ELYSE</h2>
    <div id="elyse-status">
      <h3>Check the source of a reading</h3>
      <GuideEntry id="elyse-telemetry" title="Telemetry is stale or a value appears frozen" open>
        <ol>
          <li>Read the mode banner. <strong>Lecture seule</strong> means read-only. A replay or a
            <strong> NOT_EXECUTED</strong> preview cannot confirm a hardware change.</li>
          <li>Open <strong>Télémétrie 10.20.30.10</strong>. Check the source, connection and latest update.
            If the timestamp stops advancing, treat the displayed value as unconfirmed. A setpoint alone
            does not establish a measured value.</li>
          <li>Open <strong>Journal des alarmes</strong> and compare the latest event with the Acquisition
            watchdog status. Note the time, device and exact message for the operator.</li>
        </ol>
      </GuideEntry>
      <GuideEntry id="elyse-ledger" title="SuperVision command history full · VI_COMMAND_LEDGER_FULL">
        <p>Check the command journal and record the time and last confirmed operation.
          Leave unresolved commands to the SuperVision operator. Verify the bridge session and actual
          equipment state before any new request. Repeated clicks cannot clear the command history.</p>
      </GuideEntry>
      <GuideEntry id="elyse-ack" title="Missing ACK or no confirmation after a command">
        <p>A missing acknowledgement leaves the outcome unknown. Check the journal and the independent readback.
          Do not repeat a command solely because the browser timed out. Ask the operator to resolve any
          discrepancy before continuing.</p>
      </GuideEntry>
    </div>
  </section>;
}
