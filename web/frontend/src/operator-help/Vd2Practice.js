import React, { useState } from 'react';
import { Practice, Instruction, GuideEntry } from './lab/Practice';

function RecordingExercise() {
  const [stage, setStage] = useState('setup');
  const [sample, setSample] = useState('Water');
  const [paired, setPaired] = useState(true);
  const [count, setCount] = useState('100');
  const [precision, setPrecision] = useState(false);
  const [error, setError] = useState('2');
  const [first, setFirst] = useState(true);
  const [fresh, setFresh] = useState(true);
  const [fault, setFault] = useState(false);
  const target = paired && precision;
  const limit = paired ? 10000 : 100000;
  const validCount = Number.isInteger(+count) && +count > 0 && +count <= limit;
  const validTarget = !target || (+error >= 0.001 && +error <= 1000);
  const validName = sample.trim() && !/[\\/:*?"<>|]/.test(sample);
  const valid = validCount && validTarget && validName;
  const plan = paired ? ['Sample', 'Bruit', 'Faraday', 'Pairs', 'Save']
    : ['Sample', 'Bruit', 'Base', 'Absorption', 'Save'];
  const sampleName = sample.trim();
  const reset = () => { setStage('setup'); setFault(false); };
  const flow = {
    setup: [0, paired ? 'Do Measurement' : 'Bruit', paired && !fresh ? 'position' : 'dark',
      valid ? 'Ready for practice' : 'Check the example settings',
      !validName ? 'Enter a sample name without path separators or reserved characters.'
        : !validCount ? 'Enter a whole number from 1 to ' + limit + '.'
        : !validTarget ? 'Enter an error between 0.001 and 1000 mOD.'
        : paired ? 'Assume Live is stopped, the region and reference are set, and Operate is confirmed. Check the phase against the trigger order.'
        : 'First take a dark background. At 5 Hz each button starts a separate recording. Follow the prompts for each phase.'],
    dark: [1, 'Record Bruit', paired ? 'position' : 'base', 'Background · No light',
      'The flash sequence handles Bruit automatically. For continuous light, follow the prompt to block the entrance slit until Bruit is saved. This button advances the example.'],
    position: [2, 'Confirm position', 'record', fresh ? 'Bruit saved · Check Faraday' : 'Compatible project Bruit found',
      'For this simulated ABS/BASE step, assume the light path is restored and Faraday is open. In a real run, verify the position before confirming “Faraday is open”.'],
    base: [2, 'Base', 'abs', 'Bruit saved · Base',
      'The BASE exposure needs illumination without the electron pulse. Follow the Faraday prompt and verify the actual position before confirming.'],
    abs: [3, 'Absorption', 'saved', 'Base saved · Absorption',
      'Follow the ABS prompt. Wait until saving finishes before changing samples. The next step includes a simulated save.'],
    record: [3, 'Check result', 'saved', 'Burst active · Recording pairs',
      target ? 'Watch the error estimate and the pair count. The pair limit can stop the run before the requested precision is reached.'
        : 'Watch the pair count. A cold lamp also needs warm-up time. Wait for saving to finish before changing samples.'],
    saved: [4, 'Project Manifest', 'manifest', sampleName + ' · Example saved',
      target ? 'Example stop reason — pair limit. The requested precision is unconfirmed. Check the estimate before accepting a result.'
        : paired ? count + ' pairs saved. Check the recorded count and manifest for warnings before analysis.'
        : 'Bruit, Base and Absorption are ready in the sample folder. Check Previous measurements and the manifest.'],
    manifest: [5, 'Try again', 'setup', 'Data Treatment · ' + sampleName,
      'The real Project manifest link opens Data Treatment in another tab. Try the Data Treatment exercise below to practice the analysis.'],
  };
  const [index, action, next, title, copy] = flow[stage];
  const phase = first ? ['ABS', 'BASE', 'ABS', 'BASE'] : ['BASE', 'ABS', 'BASE', 'ABS'];
  return <Practice title="VD2 recording" id="vd2-recording-demo" labels={plan} index={index} reset={reset}>
    {stage === 'setup' && <div className="oh-lab-fields">
      <label>Sample name<input data-help="Set a name for the simulated measurement."
        value={sample} maxLength={70} onChange={event => setSample(event.target.value)} /></label>
      <label>Measurement rate<select data-help="Switch between recording examples without changing the camera."
        value={paired ? '10' : '5'} onChange={event => setPaired(event.target.value === '10')}>
        <option value="5">5 Hz · separate ABS and BASE</option>
        <option value="10">10 Hz · paired ABS/BASE</option>
      </select></label>
      {paired && <label>Stop condition<select data-help="Choose a fixed pair count or a precision target for this example."
        value={precision ? 'target' : 'fixed'} onChange={event => setPrecision(event.target.value === 'target')}>
        <option value="fixed">Fixed pair count</option>
        <option value="target">Target error</option>
      </select></label>}
      <label>{paired ? (target ? 'Pair limit' : 'Pairs') : 'Frames / HIS'}
        <input data-help="Set how many frames or pairs the exercise should simulate."
          type="number" min="1" max={limit} value={count} onChange={event => setCount(event.target.value)} /></label>
      {target && <label>Maximum error (mOD)<input data-help="Simulated stopping threshold in mOD." type="number" min="0.001" max="1000" step="any"
        value={error} onChange={event => setError(event.target.value)} /></label>}
      {paired && <>
        <label className="oh-lab-check"><input data-help="Set which member of the simulated pair is ABS."
          type="checkbox" checked={first} onChange={event => setFirst(event.target.checked)} />First frame with electrons</label>
        <label className="oh-lab-check"><input data-help="Include a simulated dark background before the example recording."
          type="checkbox" checked={fresh} onChange={event => setFresh(event.target.checked)} />Measure Bruit</label>
      </>}
    </div>}
    <div className="oh-lab-pulse" aria-label="Example recording order" role="group">
      {(paired ? phase : ['Bruit', 'BASE', 'ABS']).map((item, i) =>
        <span key={item + i} data-phase={item}>{item}</span>)}
      <small>{!validCount ? 'Check count' : paired ? (target ? 'Up to ' : '') + (2 * count) + ' frames · ' + (count / 5) + ' s at 10 Hz'
        : count + ' frames per exposure series'}</small>
    </div>
    {fault ? <Instruction title="Example fault · Burst is off" action="Return to setup" onAction={reset}>
      Stop the recording. Check Measurement rate, DG645 Output and external sync with the operator.
      Do not treat this sample as valid pairs. Recheck the trigger and phase before a new run.
    </Instruction> : <Instruction title={title} action={action} onAction={() => setStage(next)}
      disabled={stage === 'setup' && !valid}
      alternative={stage === 'record' && <button data-help="Practice diagnosing missing Burst without changing a generator."
        type="button" onClick={() => setFault(true)}>Simulate missing Burst</button>}>
      {copy}
    </Instruction>}
  </Practice>;
}

export default function Vd2Practice() {
  return <div id="vd2-practice">
    <h3>Practice a VD2 recording</h3>
    <p>Try a prepared sample at 5 or 10 Hz. The diagram shows the recording order.
      The estimate excludes background, warm-up and saving. All confirmations here are simulated.</p>
    <RecordingExercise />
    <GuideEntry title="When should I reuse a Bruit or change the pair limit?">
      <p>Keep <strong>Measure Bruit</strong> selected if you need a new background. Clear it only when the project
        contains a compatible recording. If Web refuses reuse, record a new background for the current settings.</p>
      <p><strong>Fixed pair count</strong> requests a set number of pairs. For <strong>Target error</strong>,
        select the region and precision axis, then check the estimate in mOD and the stop reason.
        This exercise uses a finite pair limit. A saved file alone does not establish that the precision target was met.</p>
    </GuideEntry>
    <GuideEntry title="The camera requests Operate or a spectral reference">
      <p>Finish any active capture and check the streak camera mode in <strong>Hardware setup</strong>.
        If the interface requests Operate, confirm that mode before retrying. For a missing reference, return to Live,
        mark a signal-free interval before the pulse, confirm the reference and stop Live. Check for an existing job
        before starting another recording.</p>
    </GuideEntry>
  </div>;
}
