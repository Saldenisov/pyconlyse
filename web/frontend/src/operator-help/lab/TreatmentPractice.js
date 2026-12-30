import React, { useRef, useState } from 'react';
import { spectralSum, spectralIndividual, vd2OdLabels } from '../../treatmentOdModes';
import { Instruction, Practice } from './Practice';

function ReferenceMap({ rows, onRows }) {
  const anchor = useRef(null);
  const position = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    return Math.max(1, Math.min(60, Math.floor((event.clientY - rect.top) / rect.height * 60) + 1));
  };
  const drag = event => {
    if (anchor.current == null) return;
    const end = position(event);
    onRows([Math.min(anchor.current, end), Math.max(anchor.current, end)]);
  };
  return <div className="oh-lab-reference">
    <svg viewBox="0 0 310 180" preserveAspectRatio="none" role="img"
      aria-label="Synthetic ABS map. Time increases downward. The pulse begins at row 21."
      onPointerDown={event => {
        if (event.button !== 0) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        anchor.current = position(event);
        drag(event);
      }}
      onPointerMove={drag} onPointerUp={event => { drag(event); anchor.current = null; }}
      onLostPointerCapture={() => { anchor.current = null; }}>
      <rect width="310" height="180" fill="#122133" />
      {Array.from({ length: 60 }, (_, row) =>
        <rect key={row} x="33" y={row * 3} width="222" height="3"
          fill={row < 20 ? '#3188a6' : '#2dd5bb'}
          opacity={row < 20 ? 0.6 + 0.18 * Math.sin(row) : 0.35 + 0.64 * Math.exp(-(row - 20) / 17)} />)}
      {Array.from({ length: 15 }, (_, i) =>
        <rect key={i} x={33 + i * 15} width="12" height="180" fill="#062035" opacity={0.06 + Math.abs(7 - i) / 17} />)}
      <g fill="#e1efff" fontSize="12">
        <text x="12" y="12">1</text><text x="7" y="68">21</text><text x="7" y="177">60</text>
        <text x="260" y="64">Pulse</text>
      </g>
      <path d="M33 60H255" stroke="#fff" strokeDasharray="5 3" />
      {rows && <rect x="34" y={3 * (rows[0] - 1) + 1} width="220" height={3 * (rows[1] - rows[0] + 1) - 2}
        fill="#ffd867" fillOpacity=".22" stroke="#ffd867" strokeWidth="2" />}
    </svg>
    <div className="oh-lab-fields">
      <small>Example ABS · Time runs down the image. Drag a band above the dashed line or use the controls.</small>
      {rows && rows.map((row, i) => <label key={i}>{i === 0 ? 'First row' : 'Last row'}
        <input data-help="Set one edge of the example reference band before the simulated signal." type="number" step="1" min="1" max="60" value={row}
          onChange={event => {
            const value = event.target.value;
            onRows(rows.map((other, ix) => ix === i ? value === '' ? '' : Number(value) : other));
          }} />
      </label>)}
    </div>
  </div>;
}

export default function TreatmentPractice() {
  const [stage, setStage] = useState('load');
  const [manifest, setManifest] = useState(false);
  const [method, setMethod] = useState(spectralSum);
  const [clean, setClean] = useState(true);
  const [rows, setRows] = useState(null);
  const [name, setName] = useState('Water.dat');
  const reset = () => {
    setStage('load'); setRows(null); setName('Water.dat'); setClean(true); setMethod(spectralSum);
  };
  const validWindow = rows && rows.every(Number.isInteger) && rows[0] > 0 && rows[1] >= rows[0] && rows[1] < 21;
  const validName = /^[^<>:"/\\|?*]+\.dat$/i.test(name.trim());
  const needsWindow = method !== 'averaged';
  const saveAction = manifest ? 'Calculate new only' : 'Calculate OD';
  const finish = manifest ? 'done' : 'save';
  const actions = {
    load: [0, manifest ? 'Load manifest' : 'Select Folder', manifest ? 'reference' : 'clean',
      'Water · Separate ABS, BASE and Bruit',
      manifest ? 'Load the example manifest to select the ready sample. The queue handles calculation and saving.'
        : 'Select the example folder. This exercise assigns ABS, BASE and NOISE and opens Cleaning for ABS.'],
    clean: [1, 'Preview cleaning', 'preview', 'ABS · 12 example maps',
      'Inspect the proposed selection before applying it. Adjust SAM thresholds in Cleaning settings in the real workspace.'],
    preview: [1, 'Apply mask to H5', 'reference', 'Proposed mask · 10 of 12 kept',
      'Check the crossed-out maps. Applying writes the selection to H5 in the real application. Reset preview discards the proposal.'],
    reference: [2, needsWindow ? 'Draw ABS window' : saveAction, needsWindow ? 'calculate' : finish,
      manifest ? 'Water selected · Manifest job' : 'ABS mask applied · Choose a method',
      needsWindow ? 'For this synthetic sample the signal starts at row 21. Draw a reference interval entirely before it. The button suggests a practice band.'
        : 'Classic uses the ratio of averages. It does not need a spectral reference.'],
    calculate: [2, saveAction, finish, validWindow ? 'Reference · Rows ' + rows?.[0] + '–' + rows?.[1] : 'Check the reference window',
      validWindow ? 'The marked band precedes the pulse. Try extending it past the dashed line to see why the selection matters.'
        : 'Select whole rows in increasing order between 1 and 20. A band containing signal would bias the lamp correction.'],
    save: [3, 'Save Result', 'done', validName ? 'Result ready to save' : 'Choose a DAT file name',
      'Inspect the OD map before saving. For this exercise, use a .dat name without a folder path.'],
    done: [4, 'Try again', 'load', manifest ? 'Example queue · Water completed' : 'Result saved · Example only',
      'Practice path — Water/' + (manifest ? 'Water.dat' : name.trim()) + '. In Web, verify the actual path and open the saved result.'],
  };
  const [step, action, next, title, copy] = actions[stage];
  const showMap = stage === 'calculate' || (stage === 'reference' && needsWindow);
  return <Practice id="treatment-lab" title="Data Treatment" labels={['Source', 'Cleaning', 'Calculate', 'Save']}
    index={step} reset={reset}>
    {stage === 'load' && <div className="oh-lab-fields">
      <label>Example source<select data-help="Choose which example data set to process." value={manifest ? 'manifest' : 'folder'}
        onChange={event => setManifest(event.target.value === 'manifest')}>
        <option value="folder">Folder · Water</option>
        <option value="manifest">Project manifest · Water</option>
      </select></label>
    </div>}
    {(stage === 'clean' || stage === 'preview') && <div className="oh-lab-map" role="img"
      aria-label={stage === 'clean' ? '12 unfiltered maps' : 'Maps 4 and 11 excluded by the example mask'}>
      {Array.from({ length: 12 }, (_, i) => <span key={i}
        data-rejected={stage === 'preview' && [3, 10].includes(i)}>{i + 1}</span>)}
    </div>}
    {stage === 'reference' && <div className="oh-lab-fields">
      <label>Calculation mode<select data-help="Select an OD method for this example." value={method} onChange={e => setMethod(e.target.value)}>
        {[spectralSum, spectralIndividual, 'averaged'].map(key => <option key={key} value={key}>{vd2OdLabels[key]}</option>)}
      </select></label>
      {manifest && <label className="oh-lab-check"><input data-help="Practice map rejection before calculating the example OD."
        type="checkbox" checked={clean}
        onChange={e => setClean(e.target.checked)} />SAM cleaning for separate ABS/BASE</label>}
    </div>}
    {showMap && <ReferenceMap rows={rows} onRows={selection => { setRows(selection); setStage('calculate'); }} />}
    {stage === 'save' && <div className="oh-lab-fields">
      <label>Save Folder<input data-help="Example destination only. No actual directory is created." readOnly value="Water" /></label>
      <label>Save File Name<input data-help="Name the simulated output. No file is written."
        value={name} onChange={e => setName(e.target.value)} /></label>
    </div>}
    {stage === 'done' && <small>{vd2OdLabels[method]} · {manifest ? clean ? 'SAM requested' : 'SAM skipped' : 'ABS mask applied'}</small>}
    <Instruction title={title} action={action} disabled={(stage === 'calculate' && !validWindow) || (stage === 'save' && !validName)}
      onAction={() => { if (next === 'load') reset(); else { if (next === 'calculate') setRows([3, 16]); setStage(next); } }}
      alternative={stage === 'preview' && <button data-help="Restore the initial example preview and repeat this step."
        type="button" onClick={() => setStage('clean')}>Reset preview</button>}>
      {copy}
    </Instruction>
  </Practice>;
}
