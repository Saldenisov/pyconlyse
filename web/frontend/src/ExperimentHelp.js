import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import ExperimentStageProgress from './components/ExperimentStageProgress';
import GeneralHelp from './operator-help/GeneralHelp';
import Vd2Practice from './operator-help/Vd2Practice';
import TreatmentHelp from './operator-help/TreatmentHelp';
import GuideVideos from './operator-help/GuideVideos';
import { ElyseGuide, PreparationGuide, RecordingReference } from './operator-help/OperatorReference';
import streakCamera from './assets/experiment-help/streak-camera.jpeg';
import prepareChoice from './assets/experiment-help/vd2-prepare-current.jpg';
import powerUpWait from './assets/experiment-help/vd2-power-up-wait.jpg';
import preparationFault from './assets/experiment-help/vd2-preparation-fault.jpg';
import hardwareLamp from './assets/experiment-help/vd2-hardware-lamp.jpg';
import acquisitionLive from './assets/experiment-help/vd2-acquisition-burst-live.png';
import pairedBurst from './assets/experiment-help/vd2-paired-burst.png';
import deactivateFlash from './assets/experiment-help/vd2-deactivate-flash.jpg';
import confirmMirror from './assets/experiment-help/vd2-confirm-mirror.jpg';
import lampMirror from './assets/experiment-help/vd2-lamp-mirror.jpg';
import arduinoLow from './assets/experiment-help/vd2-arduino-low.jpg';
import fiveHz from './assets/experiment-help/vd2-five-hz.jpg';
import shutdownResult from './assets/experiment-help/vd2-unprepare-result.jpg';
import v0Ready from './assets/experiment-help/v0-prepare-ready.jpg';
import v0Scan from './assets/experiment-help/v0-scan-settings.jpg';
import v0ShutdownConfirm from './assets/experiment-help/v0-unprepare-confirm.jpg';
import v0ShutdownResult from './assets/experiment-help/v0-unprepare-result.jpg';
import v0Hardware from './assets/experiment-help/v0-hardware.jpg';
import v0OwisLock from './assets/experiment-help/v0-owis-lock.jpg';
import './css/ExperimentHelp.css';

const chapters = [
  ['help-general', 'Getting started', [
    ['general-login', 'Sign in'], ['general-password', 'Change password'],
    ['general-navigation', 'Find a tool'], ['general-problems', 'Account problems'],
  ]],
  ['help-prepare', 'Prepare Experiment', [['prepare-select', 'Choose the instrument'], ['measurement-review', 'Before measurement']]],
  ['help-vd2', 'VD2', [
    ['vd2-practice', 'Practice recording'], ['vd2-start', 'Start VD2'], ['vd2-lamp', 'Flash and continuous lamps'],
    ['vd2-record', 'Record a sample'], ['vd2-fluorescence', 'Fluorescence'], ['vd2-photodiode', 'Photodiode'],
    ['vd2-stop', 'Stop VD2'], ['vd2-faults', 'Troubleshoot VD2'],
  ]],
  ['help-treatment', 'Data Treatment', [
    ['treatment-lab', 'Practice analysis'], ['treatment-load', 'Open data'], ['treatment-clean', 'Clean frames'],
    ['treatment-calculate', 'Calculate OD'], ['treatment-save', 'Save results'], ['treatment-problems', 'Troubleshoot analysis'],
  ]],
  ['help-elyse', 'ELYSE', [['elyse-status', 'Telemetry and ACK']]],
  ['help-v0', 'V0', [
    ['v0-start', 'Start V0'], ['v0-record', 'Run a scan'], ['v0-stop', 'Stop V0'], ['v0-faults', 'Troubleshoot V0'],
  ]],
];

const preparationExamples = {
  running: {
    label: 'Preparing',
    stage: 1,
    message: 'Initializing Kymera — please wait…',
    instruction: 'Watch the stage timer and wait for the next check. Web continues tracking the operation if the page is reloaded.',
  },
  completed: {
    label: 'Ready',
    message: 'Operation completed',
    instruction: 'Check the completed stages, then click Open VD2 controls.',
  },
  failed: {
    label: 'Check failed',
    stage: 1,
    message: 'Kymera did not confirm its shutter state.',
    instruction: 'Expand the failed check, identify the device and resolve its reported fault before retrying.',
    steps: [{ step: 'Kymera shutter readback', status: 'failed', detail: 'Verify the spectrograph is online and its shutter state is known.' }],
  },
};

function ExperimentLinks({ experiment }) {
  return <div className="experiment-help-links">
    <Link data-help="Open the preparation page for this experiment. Nothing starts until you choose an action."
      to={`/experiment-preparation?experiment=${experiment}`}>Prepare or unprepare {experiment}</Link>
    <Link data-help="Leave the guide and open the experiment workspace." to={`/pump-probe-${experiment.toLowerCase()}`}>Open {experiment} controls</Link>
  </div>;
}

function GuideImage({ src, alt, markers = [], children }) {
  return <figure className="experiment-help-figure">
    <a data-help="View the full-size image." href={src} target="_blank" rel="noreferrer" aria-label={`Open image in a new tab · ${alt}`}>
      <img src={src} alt={alt} loading="lazy" />
      {markers.map(([x, y], index) => <span className="experiment-help-image-marker" key={x + ',' + y}
        style={{ left: `${x}%`, top: `${y}%` }} aria-hidden="true">{index + 1}</span>)}
    </a>
    <figcaption>{children}</figcaption>
  </figure>;
}

function GuideStep({ id, title, children, open }) {
  return <details id={id} className="experiment-help-step" open={open}>
    <summary>{title}</summary>
    <div>{children}</div>
  </details>;
}

function searchable(text) {
  return text.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

function HelpSearch({ guide }) {
  const [search, setSearch] = useState({ query: '', results: [] });

  function updateSearch(event) {
    const query = event.target.value;
    const phrase = searchable(query);
    const words = phrase.split(' ').filter(Boolean);
    // Short instrument terms such as ACK must not match the middle of "background".
    const matches = text => words.every(word => word.length <= 3 && /^[a-z]+$/.test(word)
      ? ` ${text} `.includes(` ${word} `) : text.includes(word));
    const results = words.length ? Array.from(guide.current.querySelectorAll('.experiment-help-step, #general-practice, #vd2-recording-demo, #treatment-lab'))
      .map(step => {
        const summary = step.querySelector(':scope > summary');
        const experiment = step.closest('section[id^="help-"]')?.querySelector('h2')?.textContent || 'Practice';
        const topic = step.parentElement.querySelector('h3')?.textContent || 'Interactive example';
        const title = summary?.textContent || step.getAttribute('aria-label') || topic;
        const heading = searchable(title);
        const rank = heading === phrase ? 0 : heading.includes(phrase) ? 1 : matches(heading) ? 2 : 3;
        return { step, summary, title, topic, experiment, rank };
      })
      .filter(({ step, topic, experiment }) => {
        return matches(searchable(`${experiment} ${topic} ${step.textContent}`));
      })
      .sort((a, b) => a.rank - b.rank) : [];
    setSearch({ query, results });
  }

  function openResult({ step, summary }) {
    if (summary) step.open = true;
    const target = summary || step;
    if (!summary) target.tabIndex = -1;
    target.focus({ preventScroll: true });
    step.scrollIntoView?.({ block: 'start' });
  }

  return <section className="experiment-help-search" role="search" aria-label="Experiment help">
    <label htmlFor="experiment-help-query">Search steps and errors</label>
    <input data-help="Search for a control, error message or task and select a matching section."
      id="experiment-help-query" type="search" value={search.query} onChange={updateSearch}
      placeholder="Try Bruit, fluorescence, WaveSurfer, ACK or cleaning" />
    {search.query.trim() && <>
      <p role="status">{search.results.length
        ? `${search.results.length} matching ${search.results.length === 1 ? 'step' : 'steps'}`
        : 'No matching steps. Try a device name or a shorter part of the message.'}</p>
      {search.results.length > 0 && <ul>
        {search.results.map((result, index) => <li key={index}>
          <button data-help="Jump to the matching instructions and expand the step." type="button" onClick={() => openResult(result)}>
            <strong>{result.title}</strong>
            <span>{result.experiment} · {result.topic}</span>
          </button>
        </li>)}
      </ul>}
    </>}
  </section>;
}

function PreparationExamples() {
  const [status, setStatus] = useState('running');
  const example = preparationExamples[status];

  return <div className="experiment-help-example" aria-labelledby="vd2-examples-title">
    <h4 id="vd2-examples-title">Preparation status examples</h4>
    <div className="experiment-help-example-options" role="group" aria-label="Preparation status">
      {Object.entries(preparationExamples).map(([name, { label }]) => (
        <button data-help="Show an example status and the corresponding operator instructions. This does not start preparation."
          type="button" key={name} aria-pressed={status === name} onClick={() => setStatus(name)}>{label}</button>
      ))}
    </div>
    <p className={`experiment-current-action${status === 'failed' ? ' is-error' : ''}`} role="status">{example.message}</p>
    <ExperimentStageProgress inGuide job={{ ...example, operation: 'prepare', status }} experiment="VD2" />
    <p>{example.instruction}</p>
  </div>;
}

export default function ExperimentHelp({ offline = false }) {
  const guide = useRef(null);
  const photo = useRef(null);
  function showOfflineImage(event) {
    const imageLink = event.target.closest('a[href^="data:image/"]');
    if (!imageLink) return;
    event.preventDefault();
    const image = photo.current.querySelector('img');
    image.src = imageLink.href;
    image.alt = imageLink.querySelector('img').alt;
    photo.current.showModal();
  }
  useEffect(() => {
    // The browser may have tried to resolve a bookmarked fragment before React mounted.
    const showSection = () => {
      const target = document.getElementById(window.location.hash.slice(1));
      if (!target || !guide.current?.contains(target)) return;
      if (target.matches('details.experiment-help-step')) {
        target.open = true;
        target.querySelector('summary')?.focus({ preventScroll: true });
      }
      target.scrollIntoView?.({ block: 'start' });
    };
    showSection();
    window.addEventListener('hashchange', showSection);
    return () => window.removeEventListener('hashchange', showSection);
  }, []);

  return <main className="experiment-help">
    <div className="experiment-help-layout">
      <nav className="experiment-help-toc" aria-label="Help topics">
        <h2>Contents</h2>
        <div><a className="experiment-help-toc-title" href="#help-start">Search &amp; videos</a></div>
        {chapters.map(([experimentId, name, sections]) => (
          <div key={experimentId}>
            <a href={`#${experimentId}`} className="experiment-help-toc-title">{name}</a>
            <ul>{sections.map(([id, label]) => <li key={id}><a href={`#${id}`}>{label}</a></li>)}</ul>
          </div>
        ))}
      </nav>
      <article className="experiment-help-content" ref={guide} onClick={offline ? showOfflineImage : undefined}>
        <h1 id="help-start">Pyconlyse Web help</h1>
        {offline && <p className="guide-offline">Offline edition · Practice only. Open Pyconlyse Web separately for your account or experiment.</p>}
        <HelpSearch guide={guide} />
        <p>Pause over a control or use <kbd>Tab</kbd> to focus it. Where a hint is available, it appears
          after a short delay. Press <kbd>Esc</kbd> to dismiss it. On recording pages, <strong>Help ↗</strong>
          opens the relevant guide in a separate tab.</p>
        <GuideVideos />
        <p className="experiment-help-screenshot-note">
          Click a screenshot to open it at full size. Some device readings and camera frames are simulated examples.
        </p>
        <GeneralHelp />
        <PreparationGuide />
        <div id="measurement-review">
          <h3>Before measurement</h3>
          <GuideStep title="How to read the pre-measurement checklist">
            <p>Expand <strong>Before measurement</strong> in Acquisition. A check mark describes the current
              form or reported status. An amber mark points to a setting to review. Follow the adjacent Help
              link to open the matching procedure in another tab.</p>
            <p>The checks update as you edit. They do not start a run, test the physical beam path or
              verify folder permissions. The server still checks the requested operation at launch.
              For a saved plan, verify its own rows in the plan editor.</p>
          </GuideStep>
        </div>
        <section id="help-vd2" aria-labelledby="help-vd2-title">
          <h2 id="help-vd2-title">Pump-Probe VD2</h2>
          {!offline && <ExperimentLinks experiment="VD2" />}
          <p>Standard VD2 uses the Tango coordinator and DCAM for direct camera control and readout.
            Leave HPD-TA, RemoteEx and the legacy HTTP camera bridge closed for this workflow.
            <strong> Prepare VD2</strong> handles the required power and device startup.</p>
          <Vd2Practice />

          <div id="vd2-start">
            <h3>Start VD2</h3>
            <figure className="guide-camera">
              <a data-help="Inspect the streak camera controls at full size." href={streakCamera} target="_blank" rel="noreferrer">
                <img src={streakCamera} loading="lazy" alt="Hamamatsu streak camera, reference photograph" />
              </a>
              <figcaption><strong>Find the camera controls</strong>
                <p>Open <strong>Hardware setup → Streak camera</strong> for camera mode and sweep time.
                  The spectrograph shutter has its own readback under <strong>Kymera</strong>.</p>
                <small>Reference photograph from the Treatment library. Installed accessories may differ.</small>
              </figcaption>
            </figure>
            <GuideStep title="Select VD2 and click Prepare VD2" open>
              <p>Open <strong>Prepare Experiment</strong>, select <strong>VD2</strong> and click <strong>Prepare VD2</strong>.
                The return-to dialog offers these starting configurations.</p>
              <dl className="experiment-help-options">
                <dt>Standard preparation</dt><dd>Normal startup. On a cold start, the time range is 1 µs.</dd>
                <dt>Return to Alignment</dt><dd>Return to the 1 µs alignment setup and the regions saved in this browser.</dd>
                <dt>Previous camera configuration / Previous measurement point</dt><dd>Restore the selected saved setup when available.</dd>
                <dt>Dark checkout</dt><dd>Run a dark readout test with both shutters closed and the flash lamp off.</dd>
              </dl>
              <p>Click <strong>Prepare VD2</strong> again in the dialog. If saved settings are unavailable, choose <strong>Standard preparation</strong>.</p>
              <GuideImage src={prepareChoice} alt="VD2 return-to dialog with Standard preparation and Prepare VD2">
                The selected profile is applied when you confirm <strong>Prepare VD2</strong>.
              </GuideImage>
            </GuideStep>
            <GuideStep title="Follow power, optics and camera readiness" open>
              <ol>
                <li><strong>Power supplies.</strong> Web enables the required outlets. The power-up wait gives devices time to answer.</li>
                <li><strong>Controllers and optics.</strong> Web verifies instrument communication, including DG645 and Kymera.</li>
                <li><strong>Camera and software readiness.</strong> Web verifies <strong>Focus</strong> with both shutters closed.</li>
              </ol>
              <p>The active stage, check count and timers show where the operation is. Use the examples below to compare statuses.
                If a stage fails or stops progressing, open <a data-help="Find recovery steps for failed VD2 preparation checks."
                  href="#vd2-faults">VD2 troubleshooting</a>.</p>
              <GuideImage src={powerUpWait} alt="Prepare Experiment page with DG645 power-up countdown and three VD2 stages">
                Follow the countdown on the status line. The DG645 power-up check can take up to 180 seconds after
                power is confirmed. Open the controls after the preparation result reports completion.
              </GuideImage>
              <PreparationExamples />
            </GuideStep>
            <GuideStep title="Open VD2 controls after preparation">
              <p>After completion, click <strong>Open VD2 controls</strong>. In <strong>Hardware setup</strong>, verify the time range,
                shutter states and trigger settings. Choose <strong>Operate</strong> for synchronized operation.
                Start <strong>Live</strong> and follow its shutter prompt. Check illumination in the image before adjusting measurement gain.</p>
              <p>The equipment is ready for the next action in Web. Move directly to <a data-help="Review the mirror positions and lamp selection."
                href="#vd2-lamp">lamp selection</a> or
                <a data-help="Check the recording steps for the selected measurement rate."
                  href="#vd2-record"> acquisition</a>. Keep the instrument cables and shared supplies connected.</p>
            </GuideStep>
          </div>

          <div id="vd2-lamp">
            <h3>Flash and continuous lamps</h3>
            <GuideStep title="Enable the flash lamp for a sweep up to 5 µs" open>
              <ol>
                <li>In <strong>Hardware setup → Streak camera → Time range</strong>, select a sweep of 5 µs or shorter.
                  In <strong>Delay Lines → Zaber mirror</strong>, select <strong>Flash lamp · Out · 0 mm</strong> and wait
                  for the source readback.</li>
                <li>The lamp stability test used <strong>1.5 kV</strong> on the flash-lamp supply. Confirm the approved voltage for
                  the installed lamp and repetition rate with the lab operator. Set it at the supply using the lab procedure.</li>
                <li>Under <strong>Hardware setup → Arduino</strong>, check that the controller is connected and that
                  <strong> Simmer signal</strong> shows <strong>Detected</strong> on A0 (legacy D2 shows HIGH).</li>
                <li>In <strong>Hardware setup → DG645 delay generator</strong>, click the <strong>Flash Lamp</strong> bulb.
                  The bulb shows flash permission. Verify light on the camera image.</li>
              </ol>
              <GuideImage src={hardwareLamp} markers={[[24, 31], [29.3, 32.9], [97, 30]]}
                alt="VD2 Hardware setup showing the Streak camera time range, Flash Lamp bulb and Arduino D2 input">
                In <strong>Hardware setup</strong>, find <strong>Time range</strong> (1), the <strong>Flash Lamp</strong> bulb (2)
                and the <strong>Arduino</strong> input (3). This older screenshot shows D2. Current controllers use A0.
              </GuideImage>
            </GuideStep>
            <GuideStep title="Switch the flash lamp on or off during Acquisition Live">
              <p>In <strong>Acquisition</strong>, click <strong>Live</strong> and follow the shutter prompt.
                Use the <strong>Flash Lamp</strong> bulb beside <strong>Live</strong> while viewing the camera image.
                A yellow bulb indicates flash permission. Check the image for light.</p>
              <GuideImage src={acquisitionLive} markers={[[40, 64.3], [42.5, 64.3]]}
                alt="Full VD2 Acquisition view showing the Live button and yellow Flash Lamp bulb below the 10 Hz settings">
                Start or stop <strong>Live</strong> (1) and toggle the adjacent <strong>Flash Lamp</strong> (2).
                The screenshot uses an example camera frame.
              </GuideImage>
            </GuideStep>
            <GuideStep title="Switch from the flash lamp to the continuous lamp">
              <ol>
                <li>Finish any active measurement. In <strong>Hardware setup → Streak camera → Time range</strong>,
                  select a sweep longer than 5 µs, such as 50 µs.</li>
                <li>In <strong>Deactivate flash lamp?</strong>, click <strong>Deactivate and change range</strong>.
                  This blocks the flash pulses and stops Live if it was running.</li>
              </ol>
              <GuideImage src={deactivateFlash} alt="Deactivate flash lamp confirmation above VD2 Hardware setup">
                Select <strong>Deactivate and change range</strong> to apply the longer time range.
              </GuideImage>
              <ol start="3">
                <li>In <strong>Move mirror to continuous lamp?</strong>, click <strong>Move mirror</strong>.
                  If you chose <strong>Later</strong>, open <strong>Delay Lines → Zaber mirror</strong> and select
                  <strong> Continuous lamp · In · 50 mm</strong> there. Wait for <strong>State: ON</strong> and
                  <strong> Source: Continuous lamp · In</strong> at 50 mm. The readback updates while the stage moves.</li>
              </ol>
              <GuideImage src={confirmMirror} alt="Move mirror to continuous lamp dialog with Later and Move mirror buttons">
                Click <strong>Move mirror</strong>, or click <strong>Later</strong> and use the Zaber preset in <strong>Delay Lines</strong>.
              </GuideImage>
              <GuideImage src={lampMirror} markers={[[44, 66], [29, 52.3]]}
                alt="Delay Lines with the Zaber mirror confirmed at 50 mm and the continuous source selected">
                Click <strong>Continuous lamp · In · 50 mm</strong> (1). When the move finishes the readback (2) shows
                <strong> ON</strong>, <strong>50.0000 mm</strong> and <strong>Continuous lamp · In</strong>.
              </GuideImage>
              <ol start="4">
                <li>Use the continuous lamp’s own controls to switch it on, then verify the light in <strong>Live</strong>.
                  For <strong>Bruit</strong>, follow the prompts to block the entrance slit and unblock it after the background is saved.</li>
              </ol>
            </GuideStep>
            <GuideStep title="Switch back to the flash lamp">
              <p>Stop <strong>Live</strong>. In <strong>Hardware setup → Streak camera → Time range</strong>,
                select a sweep of 5 µs or shorter. In <strong>Delay Lines → Zaber mirror</strong>, select
                <strong> Flash lamp · Out · 0 mm</strong> and wait for the source readback.
                Check <strong>Arduino</strong> for <strong>Simmer signal · Detected</strong> (legacy D2 HIGH). Toggle <strong>Flash Lamp</strong> in
                <strong> Hardware setup</strong> or beside <strong>Live</strong> in <strong>Acquisition</strong>.
                Verify illumination in <strong>Live</strong>.</p>
              <GuideImage src={lampMirror} markers={[[23.5, 66], [29, 52.3]]}
                alt="Delay Lines with the Flash lamp Out preset beside the Continuous lamp In preset">
                Click <strong>Flash lamp · Out · 0 mm</strong> (1), then wait until the readback (2) shows <strong>ON</strong>,
                <strong> 0 mm</strong> and <strong>Flash lamp · Out</strong>.
              </GuideImage>
            </GuideStep>
          </div>

          <div id="vd2-record">
            <h3>Record a sample</h3>
            <div className="experiment-help-links">
              <a data-help="Read how to record fluorescence and select a compatible background."
                href="#vd2-fluorescence">Fluorescence</a><a data-help="Check scope modes, saved waveforms and correction requirements."
                href="#vd2-photodiode">Photodiode</a>
              <a data-help="Find recovery steps for camera, lamp and recording problems."
                href="#vd2-faults">Troubleshooting</a><a data-help="Return to the search box and video guides."
                href="#help-start">Search all topics</a>
            </div>
            <GuideStep id="vd2-folder-check" title="Set the folder, sample and analysis region">
              <p>In <strong>Acquisition</strong>, select <strong>10 Hz · paired ABS/BASE</strong> for paired recording.
                Choose the <strong>Everest folder</strong> and enter <strong>Sample name</strong>.
                In the compact <strong>Sample stage</strong> field, enter the target in millimetres and press
                <kbd> Enter</kbd>. Right-click the target for saved samples where available. In a separate stage
                panel use <strong>Move</strong>. Check the position readback before recording.
                Click <strong>Live</strong> in the <strong>Paired ABS/BASE · 10 Hz</strong> panel and confirm
                <strong> Open shutters and start Live</strong>. Select <strong>Rectangle</strong> and drag across the useful signal region.</p>
              <GuideImage src={acquisitionLive} markers={[[40, 64.3], [15, 24.6], [45.25, 64.3]]}
                alt="VD2 Acquisition with Live, Rectangle, and green Burst during a 10 Hz preview">
                Click <strong>Live</strong> (1) in the recording panel. Use <strong>Rectangle</strong> (2) above the image,
                then check the kinetics and spectrum below the map. <strong>Burst</strong> (3) is green during this 10 Hz Live example.
              </GuideImage>
              <p><strong>Burst is required for 10 Hz.</strong> With external sync, the DG645 produces two pulses for each
                5 Hz accelerator trigger. Check the <strong>Burst</strong> indicator when 10 Hz Live is running
                and during the 10 Hz recording.</p>
            </GuideStep>
            <GuideStep id="vd2-phases" title="Record at 5 Hz or 10 Hz">
              <p><strong>5 Hz.</strong> Record <strong>Bruit</strong>, <strong>Base</strong> and <strong>Absorption</strong> separately.
                Check <strong>Frames / HIS</strong> before each phase. Enter a whole number from 1 to 100000.
                Wait for any pending camera operation to finish and check the conversion queue before retrying.
                Confirm the required Faraday position for each phase. Web blocks flash pulses for Bruit.</p>
              <GuideImage src={fiveHz} alt="VD2 Acquisition at 5 Hz with separate Bruit, Base and Absorption controls">
                Select <strong>5 Hz · separate ABS and BASE</strong> and use the three phase buttons in the recording panel.
              </GuideImage>
              <p><strong>10 Hz.</strong> Choose <strong>Fixed pair count</strong> or <strong>Target error</strong>,
                then click <strong>Do Measurement</strong>. <strong>Measure Bruit</strong> records a new background.
                Clearing it reuses a compatible background from the project. Follow the prompts for Faraday and check its actual position
                before confirming. The progress bar covers Bruit, lamp warm-up, recording and saving.</p>
              <GuideImage src={acquisitionLive} markers={[[53.75, 64.3]]}
                alt="VD2 Acquisition at 10 Hz with pair count, Bruit and Do Measurement controls">
                <strong>Do Measurement</strong> (1) sits below the pair and Bruit settings, on the same row as <strong>Live</strong>.
              </GuideImage>
              <p>Web enables and verifies <strong>Burst</strong> automatically for both 10 Hz <strong>Bruit</strong> and
                <strong> ABS/BASE</strong>. Check for a green <strong>Burst</strong> indicator during each active recording phase.
                If it stays off during capture, stop and check <strong>Measurement rate</strong>, <strong>DG645 Output</strong>
                and external synchronization.</p>
              <GuideImage src={pairedBurst} markers={[[45.25, 64.7]]}
                alt="Recording ABS/BASE pairs at 10 Hz with the Burst indicator green beside the lamp">
                During <strong>Recording ABS/BASE pairs</strong>, <strong>Burst</strong> (1) is green.
                This example uses simulated instrument readings.
              </GuideImage>
              <p>A cold flash lamp uses 100 warm-up frames, about 10 seconds at 10 Hz.
                For 100 ABS/BASE pairs, allow about 20 seconds for the pair recording itself. Wait for saving to finish.</p>
              <p>Left-click <strong>Do Measurement</strong> for one recording. For a sequence, use <strong>Plan Measurement</strong>,
                choose the samples and click <strong>Apply plan</strong>. Right-click <strong>Do Measurement</strong> and choose
                <strong> Start measurement according to plan</strong>. Check the displayed grating, wavelength and sweep before confirming.</p>
              <p>To repeat, change the optics or sweep, verify the reference and start the plan again. Explicit Cherenkov sweep
                choices stay with their rows. This browser retains the plan for this account, folder and measurement mode
                until you select <strong>Clear plan</strong> in the editor.</p>
              <p>For a guided video, right-click <strong>Do Measurement</strong> and choose <strong>Show step-by-step demo</strong>.</p>
            </GuideStep>
            <GuideStep title="Change the spectrograph grating">
              <p>Finish recording, then open <strong>Hardware setup → Spectrograph → Grating</strong> and select the required grating.
                Wait for the new grating to appear in the readback. Verify the wavelength and update the spectral reference
                before recording with the new spectral window.</p>
              <GuideImage src={hardwareLamp} markers={[[78, 35]]}
                alt="VD2 Hardware setup with the Grating selector in the Spectrograph panel">
                Use the <strong>Grating</strong> selector in <strong>Spectrograph</strong> (1).
              </GuideImage>
            </GuideStep>
          </div>

          <RecordingReference />
          <div id="vd2-stop">
            <h3>Stop VD2</h3>
            <GuideStep title="Unprepare and check the result" open>
              <ol>
                <li>Stop Live or recording, let the files finish saving and close Faraday for shutdown.</li>
                <li>Choose <strong>Prepare Experiment → VD2 → Unprepare VD2</strong>. Set the flash lamp supply to
                  <strong> 0 V</strong>, verify the reading on its display, then confirm in the dialog.
                  Web handles flash permission, shutter closure, Focus, readout release and dedicated power outputs.</li>
                <li>Wait until <strong>Last operation</strong> shows completion and all three stages are complete.
                  Keep cables and shared supplies connected.
                  If the continuous Xe lamp was used, switch it off at its own control and keep its cooling outlet powered.</li>
              </ol>
              <GuideImage src={shutdownResult} alt="VD2 shutdown result with all three stages completed">
                A completed shutdown confirms the dedicated supplies are off and identifies the supplies retained for cooling and motion.
              </GuideImage>
            </GuideStep>
          </div>

          <div id="vd2-faults">
            <h3>VD2 troubleshooting</h3>
            <GuideStep id="vd2-timing" title="The power-up or DG645 wait is still running">
              <p>Check whether the current stage timer and check count are updating. Leave the existing operation running while Web
                verifies the device. If it reports a transport error, read the failed device entry in <strong>Last operation</strong>.</p>
            </GuideStep>
            <GuideStep id="vd2-connection" title="Camera status unavailable or VD2 Tango disconnected">
              <p>Check the timestamp in the error tray. If a request timed out, check the operation status first.
                Open <strong>Hardware setup</strong> and inspect the affected device. When the instrument is idle,
                its connection indicator offers <strong>Reconnect</strong> on right-click where supported.
                Wait for a new readback before repeating any operation.</p>
            </GuideStep>
            <GuideStep id="vd2-background" title="Bruit missing or incompatible with this measurement">
              <p>Check the sample and project folder. At 10 Hz, select <strong>Measure Bruit</strong> to record
                a new background. With reuse selected, the server verifies the background when starting.
                At 5 Hz, check <strong>Noise Source</strong> and the completed Bruit for this sample before Base or Absorption.</p>
            </GuideStep>
            <GuideStep id="vd2-reference-check" title="No spectral reference for the current setup">
              <p>In <strong>Spectral reference</strong>, review the pre-pulse region on a calibrated image
                and confirm the reference for the current settings. Check the grating, central wavelength,
                time range and timing against the reference you intend to use. A single paired measurement
                needs a confirmed reference. Fluorescence uses a dark background instead.</p>
            </GuideStep>
            <GuideStep id="vd2-plan-check" title="Plan interrupted or settings changed">
              <p>Check the last completed sample and the current operation before restarting.
                In <strong>Plan Measurement</strong>, check holder positions, gains, counts and Bruit selection.
                Verify the optics and sweep, then apply the reviewed rows. A plan uses its saved sample rows.
                Right-click <strong>Do Measurement</strong> to open the plan menu.</p>
            </GuideStep>
            <GuideStep id="vd2-kymera" title="Prepare stays on Initializing Kymera" open>
              <p>Expand the failed stage or check the current timer. Check the Kymera device state and USB connection.
                Ensure a separate HPD-TA session has released the spectrograph before retrying Prepare.</p>
              <GuideImage src={preparationFault} alt="Expanded failed VD2 preparation with Kymera shutter readback error">
                Open <strong>Previous VD2 Prepare failed</strong> and expand <strong>1 failed checks</strong> to see
                the specific instrument and readback.
              </GuideImage>
            </GuideStep>
            <GuideStep id="vd2-shutter" title="Preparation failed at shutter closure or Focus">
              <p>In <strong>Prepare Experiment → Last operation</strong>, expand the failed check to see which instrument
                needs attention. In <strong>Hardware setup</strong>, check the camera and Kymera connections,
                both shutter readbacks and the streak camera <strong>Mode</strong>.
                Retry <strong>Prepare VD2</strong> after the device responds and confirms its state.</p>
            </GuideStep>
            <GuideStep id="vd2-simmer" title="Flash permit unavailable or simmer unconfirmed">
              <p>Open <strong>Hardware setup → Arduino → Check status</strong>. An unavailable controller indicates a connection problem.
                On A0, <strong>Monitor only</strong> means the firmware blocks ARM even when a voltage is present.
                Min and max describe recent samples. The controller checks the current input. A recovered signal
                does not automatically re-enable flash permission.</p>
              <GuideImage src={arduinoLow} alt="VD2 Hardware setup showing Arduino connected with D2 LOW and flash permit off">
                In the <strong>Arduino</strong> card, click <strong>Check status</strong>. Wait for the connection and <strong>Simmer signal</strong>
                readings before retrying flash permission.
              </GuideImage>
            </GuideStep>
            <GuideStep id="vd2-dark-image" title="Lamp flashes but the camera image is dark">
              <p>Verify the flash-lamp position, camera <strong>Operate</strong> mode, both shutters and DG645 output.
                If Live is waiting for frames, check the selected trigger source. If frames arrive without light, verify the timing
                profile for the current time range before adjusting gain.</p>
            </GuideStep>
            <GuideStep id="vd2-mirror" title="Mirror move was not confirmed or the wrong lamp source is shown">
              <p>Open <strong>Delay Lines → Zaber mirror</strong>. Check <strong>State</strong>, <strong>Position</strong> and
                <strong> Source</strong>. If it is moving, wait for the position and source to agree.
                If it is idle between presets, select the preset for the current time range. If a device error remains,
                read the stage error before continuing to Live.</p>
            </GuideStep>
            <GuideStep id="vd2-disabled" title="Do Measurement is disabled">
              <p>Pause over <strong>Do Measurement</strong> to see which check is blocking a single recording.
                For a saved plan, right-click the button or focus it and press <kbd>Shift+F10</kbd>.
                Check the message below <strong>Start measurement according to plan</strong>.
                The plan uses its own sample rows and frame counts.</p>
              <p>Verify that VD2 is prepared, the folder and sample are set, and the 10 Hz stop condition is valid.
                In Target error mode, check the selected analysis region and reference settings. Wait for any other recording,
                save or reference operation to finish.</p>
            </GuideStep>
            <GuideStep id="vd2-unprepare" title="Unprepare reports an error or retains power">
              <p>Read the failed check in <strong>Last operation</strong>. Wait for any recording or save to finish.
                Leave retained supplies powered until the reported check can be completed.</p>
            </GuideStep>
          </div>
        </section>

        <TreatmentHelp />
        <ElyseGuide />
        <section id="help-v0" aria-labelledby="help-v0-title">
          <h2 id="help-v0-title">Pump-Probe V0</h2>
          {!offline && <ExperimentLinks experiment="V0" />}
          <div id="v0-start">
            <h3>Start V0</h3>
            <GuideStep title="Prepare V0 and open its controls" open>
              <p>If VD2 is using shared equipment, complete <strong>Unprepare VD2</strong> first.
                Choose <strong>Prepare Experiment → V0 → Prepare V0</strong>.
                Watch <strong>Power supplies</strong>, <strong>Controllers and axes</strong>, and
                <strong> Newton / Shamrock and synchronization</strong>.</p>
              <p>After the operation completes, click <strong>Open V0 controls</strong>.
                Use <strong>Alignment → Optical Density Alignment</strong> to view the live signal and
                <strong> Alignment → Laser Alignment</strong> for the laser pointing controllers.</p>
              <GuideImage src={v0Ready} alt="Prepare Experiment with V0 selected, all stages completed and Open V0 controls">
                In <strong>Prepare Experiment</strong>, select <strong>V0</strong>, then click <strong>Prepare V0</strong>.
                When <strong>Stages completed</strong> reads <strong>3 / 3</strong>, click <strong>Open V0 controls</strong>.
              </GuideImage>
            </GuideStep>
          </div>
          <div id="v0-record">
            <h3>Run a scan</h3>
            <GuideStep id="v0-resume" title="Inspect a saved recording without interrupting the scan">
              <p>Choose an earlier recording and select <strong>File OD</strong> to review the heatmap, kinetics
                and spectrum. Check the source in the heatmap title. Select <strong>Live OD</strong> to follow
                the running scan again. The display selection leaves acquisition running.</p>
              <p>If a scan was interrupted, first verify its sample and delay plan. Use <strong>Continue</strong>
                when the controller offers it. <strong>Start</strong> requests a new scan.</p>
            </GuideStep>
            <GuideStep id="v0-folder-check" title="Set the sample, delays and count, then click Start" open>
              <ol>
                <li>In <strong>Acquisition</strong>, choose the folder and enter <strong>Sample name</strong>.
                  Set the <strong>Sample translation stage</strong> target or click a saved position. If you enter a target,
                  click <strong>Move</strong> and wait for the real position to match.</li>
                <li>Set the scan start, delay step, point count and <strong>Pulses / point</strong>.
                  Check <strong>Real zero</strong> and the resulting travel against the plan.</li>
                <li>Confirm the required Faraday position and click <strong>Start</strong>. Watch the pulse and point counters,
                  current spectra and OD. After saving, select the recording to review the heatmap, kinetics and spectrum.</li>
              </ol>
              <GuideImage src={v0Scan} alt="Full V0 Acquisition screen with sample-stage targets, folder, recordings and scan settings">
                The sample stage and folder are above the plots. Scroll to <strong>Scan settings</strong> for the delay plan,
                <strong> Pulses / point</strong> and <strong>Start</strong>.
              </GuideImage>
            </GuideStep>
          </div>
          <div id="v0-stop">
            <h3>Stop V0</h3>
            <GuideStep title="Verify stage parking and Andor warm-up" open>
              <p>Stop the scan, let the data save, stop <strong>Real time</strong> and close Faraday.
                Choose <strong>Prepare Experiment → V0 → Unprepare V0</strong> and confirm.
                Web parks the delay axis at 0 mm and keeps Andor powered until the CCD reaches 0 °C or warmer
                and the SDK is released. Follow the temperature in the status line. If warm-up reaches the 15-minute timeout,
                the result reports that camera power was retained.</p>
              <GuideImage src={v0ShutdownConfirm} alt="V0 Unprepare confirmation with Cancel and OK buttons">
                Click <strong>OK</strong> to start the shutdown and watch its stage readbacks.
              </GuideImage>
              <GuideImage src={v0ShutdownResult} alt="V0 shutdown result with all stages complete and shared supplies retained">
                When all three stages are complete, the result confirms that the dedicated supplies are off.
                Leave shared OWIS and STANDA supplies connected.
              </GuideImage>
            </GuideStep>
          </div>
          <div id="v0-faults">
            <h3>V0 troubleshooting</h3>
            <GuideStep id="v0-scan-check" title="Check the delay plan, quality filter or BG_level">
              <p>Review the point count, first and last delays, Real zero and pulses per point.
                If the preview differs from the requested plan, check the imported delay list and configuration.
                A dark test cannot use the quality filter. For a filtered scan, the threshold must be positive
                and no greater than 1000 mOD. If the Andor RAW profile reports an unverified BG_level,
                ask the instrument operator to verify the readout profile before recording.</p>
            </GuideStep>
            <GuideStep id="v0-hardware" title="Andor or DG645 is unavailable, or Start is refused" open>
              <p>Read the failed check in <strong>Last operation</strong>, then verify the device in <strong>Hardware</strong>.
                If Andor is ready but Live has no spectra, verify the external triggers. If the delay plan is rejected,
                check Real zero and the calculated stage positions before retrying.</p>
              <GuideImage src={v0Hardware} alt="V0 Hardware view with Andor Newton CCD, Andor Shamrock and DG645 panels">
                Open <strong>Hardware</strong>. Check <strong>Andor Newton CCD</strong>, <strong>Andor Shamrock</strong>
                and <strong>DG645</strong> under their own panels.
              </GuideImage>
            </GuideStep>
            <GuideStep id="v0-owis" title="OWIS is locked or the delay axis did not park">
              <p>Let the client that owns the movement finish and release the axis. Repeat <strong>Unprepare V0</strong>
                after the stage is idle. Leave OWIS powered while the result is unverified.</p>
              <GuideImage src={v0OwisLock} alt="Expanded V0 Unprepare warning about OWIS ownership lock and retained power">
                Open <strong>Previous V0 Unprepare failed</strong> and expand the failed check to see the OWIS ownership error.
              </GuideImage>
            </GuideStep>
          </div>
        </section>
      </article>
      {offline && <dialog ref={photo} aria-label="Full-size guide image" className="guide-image-dialog">
        <button data-help="Return to the instructions." type="button" onClick={() => photo.current.close()}>Close image</button>
        <img alt="" />
      </dialog>}
    </div>
  </main>;
}
