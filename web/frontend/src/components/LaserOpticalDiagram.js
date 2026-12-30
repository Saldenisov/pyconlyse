import React, { useEffect, useRef, useState } from 'react';
import { orderedPointEntries } from './LaserPointPresetEditor';

const valueText = (value) => value !== null && value !== undefined && Number.isFinite(Number(value))
  ? Number(value).toFixed(1).replace(/\.0$/, '') : '—';
export const opticConnected = (optic = {}) => !optic.disconnected
  && !['FAULT', 'OFF', 'UNKNOWN', 'UNREACHABLE'].includes(String(optic.state || 'UNKNOWN').toUpperCase().split('.').pop());

const connectionReason = (device) => device.hardware_lifecycle_status
  || `Device state ${device.state || 'UNKNOWN'} · ${device.hardware_connection_state || 'connection not confirmed'}`;

const Aperture = ({ role, label, optic, x, y, disabled, onMove, pointButtons, plate = false }) => {
  const inputRef = useRef(null);
  const [draft, setDraft] = useState(valueText(optic?.position));
  const [dirty, setDirty] = useState(false);
  const connected = opticConnected(optic);
  useEffect(() => { if (!dirty) setDraft(valueText(optic?.position)); }, [optic?.position, dirty]);
  const current = Number(optic?.position);
  const valid = draft.trim() !== '' && Number.isFinite(Number(draft)) && Number(draft) >= 0 && Number(draft) <= 100;
  const blocked = disabled || !connected || optic?.move_supported === false;
  const submit = async (event) => {
    event.preventDefault();
    if (blocked || !valid || !dirty) return;
    if (await onMove(optic, Number(draft))) setDirty(false);
  };
  return (
    <div className={'laser-table-aperture ' + (plate ? 'laser-table-waveplate ' : '') + (connected ? 'connected' : 'unavailable')}
      style={{ left: x + '%', top: y + '%' }} data-optic-role={role}>
      <span className="laser-table-caption">{label}</span>
      <button type="button" className="laser-table-iris" aria-label={label + ' aperture · ' + role}
        title={`${label} · ${optic?.device || role}${connected ? '' : ' · ' + connectionReason(optic)}`}
        onClick={() => { inputRef.current?.focus(); inputRef.current?.select(); }}
        onContextMenu={(event) => { event.preventDefault(); inputRef.current?.focus(); inputRef.current?.select(); }}>
        <i style={{ width: (Number.isFinite(current) ? 4 + Math.sqrt(Math.max(0, current) / 100) * 28 : 4) + 'px',
          height: (Number.isFinite(current) ? 4 + Math.sqrt(Math.max(0, current) / 100) * 28 : 4) + 'px' }} />
      </button>
      <form onSubmit={submit} className="laser-table-opening">
        <input data-help="Enter the desired opening as a percentage of full travel."
          ref={inputRef} aria-label={label + ' opening (%)'} type="number" min="0" max="100" step="0.1"
          value={draft === '—' ? '' : draft} placeholder="—" disabled={blocked}
          onChange={(event) => { setDraft(event.target.value); setDirty(true); }} />
        <span>%</span>
        {dirty && <button data-help="Move the diaphragm to the entered opening."
          type="submit" aria-label={'Apply ' + label + ' opening'} disabled={blocked || !valid}>↵</button>}
      </form>
      {pointButtons}
    </div>
  );
};

const DelayLine = ({ hardware, axis, disabled, onMove, onStop }) => {
  const current = axis?.position;
  const [target, setTarget] = useState(current == null ? '' : String(current));
  const [dirty, setDirty] = useState(false);
  const [step, setStep] = useState(1);
  const [pendingTarget, setPendingTarget] = useState(null);
  useEffect(() => { if (!dirty) setTarget(current == null ? '' : String(current)); }, [current, dirty]);
  useEffect(() => {
    if (pendingTarget !== null && current != null && Math.abs(Number(current) - pendingTarget) <= 0.01) {
      setPendingTarget(null);
    }
  }, [current, pendingTarget]);
  const connected = Boolean(hardware) && opticConnected(hardware);
  const validAxis = Number.isInteger(Number(axis?.axis)) && Number(axis.axis) > 0;
  const moving = ['MOVING', 'RUNNING'].includes(String(hardware?.state).toUpperCase().split('.').pop());
  const blocked = disabled || !connected || !hardware?.ready || !hardware?.move_supported
    || !validAxis || current == null || !Number.isFinite(Number(current)) || moving || pendingTarget !== null;
  const valid = target.trim() !== '' && Number.isFinite(Number(target))
    && (axis?.minimum == null || Number(target) >= Number(axis.minimum))
    && (axis?.maximum == null || Number(target) <= Number(axis.maximum));
  const moveTo = async (value) => {
    if (blocked || !Number.isFinite(value) || !onMove) return;
    setPendingTarget(value);
    if (await onMove(hardware, Number(axis.axis), value)) {
      setTarget(String(value));
      setDirty(true);
    } else setPendingTarget(null);
  };
  return (
    <div className={'laser-table-delay-line ' + (connected ? 'connected' : 'unavailable')}
      aria-label="Delay line controls">
      <div className="laser-table-delay-heading">
        <strong>Delay line</strong>
        <span className="laser-table-delay-readback" title={hardware ? `Axis ${axis?.axis ?? '—'}` : 'Controlled from Laser Pointing 2'}>
          <output aria-label="Delay line current position">
            {current != null && Number.isFinite(Number(current)) ? Number(current).toFixed(3) : '—'}
          </output> mm
        </span>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); if (valid) moveTo(Number(target)); }}>
        <label>Target<input data-help="Enter an absolute delay line position. Check the displayed units."
          aria-label="Delay line target" type="number" step="any"
          min={axis?.minimum ?? undefined} max={axis?.maximum ?? undefined} value={target}
          disabled={blocked} onChange={(event) => { setTarget(event.target.value); setDirty(true); }} /></label>
        <button data-help="Move the delay line to the entered position."
          type="submit" disabled={blocked || !valid || !onMove} aria-label="Move delay line to target">Move</button>
        <button data-help="Request a stop on the delay line."
          type="button" disabled={disabled || !connected || !validAxis || hardware?.stop_supported === false || !onStop}
          onClick={async () => { if (await onStop(hardware, Number(axis.axis))) setPendingTarget(null); }} aria-label="Stop delay line">Stop</button>
      </form>
      <div className="laser-table-delay-jog">
        <button data-help="Move to a smaller position by the selected step."
          type="button" aria-label="Decrease delay line position" disabled={blocked || !onMove}
          onClick={() => moveTo(Number(current) - step)}>←</button>
        <label>Step<select data-help="Distance used by each relative move." aria-label="Delay line step" value={step} disabled={blocked}
          onChange={(event) => setStep(Number(event.target.value))}>
          {[0.1, 1, 10, 100].map(value => <option key={value} value={value}>{value}</option>)}
        </select></label>
        <button data-help="Move to a larger position by the selected step."
          type="button" aria-label="Increase delay line position" disabled={blocked || !onMove}
          onClick={() => moveTo(Number(current) + step)}>→</button>
        {pendingTarget !== null && <small role="status">→ {pendingTarget}</small>}
        {!hardware && <small className="laser-table-delay-owner">LP2</small>}
      </div>
    </div>
  );
};

const Flipper = ({ optic, label, x, y, disabled, onMove }) => {
  const connected = Boolean(optic) && opticConnected(optic);
  const blocked = disabled || !connected || !optic.move_supported;
  const commandState = optic?.commanded_flipper_state;
  const raised = commandState === 'UP_BLOCKED';
  const lowered = commandState === 'DOWN_CLEAR';
  return (
    <div className={'laser-table-flipper ' + (connected ? 'connected' : (optic ? 'unavailable' : 'context'))}
      style={{left:x + '%', top:y + '%'}} aria-label={label + ' flipper'} data-optic-role={optic?.role || label}>
      <span className={'laser-table-flipper-blade ' + (raised ? 'raised' : '')} aria-hidden="true" />
      <span className="laser-table-flipper-label">{label}</span>
      <div>
        <button type="button" aria-label={'Raise ' + label + ' flipper'} title="Raise / block"
          aria-pressed={raised} disabled={blocked} onClick={() => onMove(optic, -1)}>↑</button>
        <button type="button" aria-label={'Lower ' + label + ' flipper'} title="Lower / clear"
          aria-pressed={lowered} disabled={blocked} onClick={() => onMove(optic, 1)}>↓</button>
      </div>
      <small>{raised ? 'Raised' : (lowered ? 'Lowered' : '—')}</small>
    </div>
  );
};

const LaserOpticalDiagram = ({ point, points = [], snapshot, onEdit, onApplyPoint,
  onMoveOptic, onMoveAxis, onMoveStage, onStopStage, disabled, pointDisabled, movableAxisRoles }) => {
  const [step, setStep] = useState(0.5);
  const optics = snapshot.other_devices || snapshot.diaphragms || [];
  const entries = orderedPointEntries(point?.settings || {});
  const secondPath = (snapshot.actuators || []).some(item => /Actuator[XY][34]$/i.test(item.role))
    || entries.some(([role]) => /^TranslationStage/i.test(role));
  const opticFor = (role) => optics.find(item => item.role === role);
  const workingEntry = Object.entries(snapshot.rules || {}).find(([name]) => name.toLowerCase() === 'working');
  const workingPoint = workingEntry
    ? { name: workingEntry[0], settings: workingEntry[1], number: 'working' } : null;
  const main = opticFor('MainLaserDiaphragm1');
  // Labels refer to physical apertures, not camera-specific aliases. DV01 is
  // Cam1 D1 but Cam2 MainLaserDiaphragm2; DV02 is shared by the two controllers.
  const apertures = [
    {label:'D1', optic:opticFor(secondPath ? 'MainLaserDiaphragm2' : 'CrimpingDiaphragm1'), x:46.5, y:52.7},
    {label:'D2', optic:opticFor(secondPath ? 'CrimpingDiaphragm1' : 'CrimpingDiaphragm2'), x:60.5, y:52.7},
    {label:'D3', optic:secondPath ? opticFor('CrimpingDiaphragm2') : null, x:74.5, y:81.08},
  ];
  const hardware = (snapshot.manual_devices || []).find(item => /^TranslationStage1$/i.test(item.role));
  const configuredStage = entries.find(([role]) => role === hardware?.role)?.[1];
  const configuredAxis = Array.isArray(configuredStage) ? Number(configuredStage[0]) : null;
  const stageAxis = configuredAxis === null
    ? (hardware?.axes?.length === 1 ? hardware.axes[0] : undefined)
    : hardware?.axes?.find(item => Number(item.axis) === configuredAxis);
  const axisControl = (mirror, axis, left, top, dock) => {
    const role = 'Actuator' + axis + mirror;
    const actuator = (snapshot.actuators || []).find((item) => item.role === role);
    if (!actuator) return <div key={role} className={'laser-table-axis context dock-' + dock}
      style={{left:left + '%', top:top + '%'}} aria-label={'Mirror ' + mirror + ' ' + axis}>
      <span className="laser-table-axis-label">{axis}{mirror}</span>
    </div>;
    const connected = opticConnected(actuator);
    const movable = connected && actuator?.ready && actuator?.move_supported !== false
      && (!movableAxisRoles || movableAxisRoles.includes(role))
      && Number.isFinite(Number(actuator.position)) && actuator.position !== null
      && !['MOVING', 'RUNNING'].includes(String(actuator.state).toUpperCase().split('.').pop());
    const roleLabel = role || ('mirror ' + (mirror + 1) + ' ' + axis);
    const axisLabel = role ? role.replace(/^Actuator/i, '') : `${axis}?`;
    const mirrorNumber = mirror;
    return (
      <div className={'laser-table-axis dock-' + dock + ' ' + (connected ? 'connected' : 'unavailable')} key={mirror + axis}
        style={{ left: left + '%', top: top + '%' }} aria-label={'Mirror ' + mirrorNumber + ' ' + axis}>
        <div>
          <button data-help="Send one negative mirror adjustment using the selected step." type="button" aria-label={'Decrease ' + roleLabel}
            disabled={disabled || !movable} onClick={() => onMoveAxis(actuator, Number(actuator.position) - step)}>←</button>
          <button data-help="Send one positive mirror adjustment using the selected step." type="button" aria-label={'Increase ' + roleLabel}
            disabled={disabled || !movable} onClick={() => onMoveAxis(actuator, Number(actuator.position) + step)}>→</button>
        </div>
        <span className="laser-table-axis-label" title={`${actuator.device || role}${connected ? '' : ' · ' + connectionReason(actuator)}`}>{axisLabel}</span>
      </div>
    );
  };
  const presets = (index) => (
    <div className="laser-table-presets">
      {points.filter((item) => Math.floor((item.number - 1) / 3) === index).map((item) => (
        <button key={item.name} type="button" className={snapshot.active_point === item.name ? 'selected' : ''}
          aria-label={'Point ' + item.number + ' preset'} aria-haspopup="dialog" disabled={pointDisabled}
          title={item.name + ' · right-click to redefine'}
          onClick={() => onApplyPoint(item)} onContextMenu={(event) => onEdit(event, item)}
          onKeyDown={(event) => {
            if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) onEdit(event, item);
          }}>P{item.number}</button>
      ))}
    </div>
  );
  const mirrorClass = (number) => {
    const axes = (snapshot.actuators || []).filter(item => new RegExp('^Actuator[XY]' + number + '$', 'i').test(item.role));
    return 'laser-table-mirror ' + (!axes.length ? 'context' : (axes.length === 2 && axes.every(opticConnected) ? 'connected' : 'unavailable'));
  };
  const connectionIssues = [
    ...(main ? [{ label: 'DM', device: main }] : []),
    ...apertures.filter(({ optic }) => optic).map(({ label, optic }) => ({ label, device: optic })),
    ...(snapshot.actuators || []).map(device => ({ label: device.role.replace(/^Actuator/, ''), device })),
    ...['Shutter1', 'Shutter2', 'HalfWavePlate1'].map(role => ({
      label: { Shutter1: 'S1', Shutter2: 'S2', HalfWavePlate1: 'λ/2' }[role], device: opticFor(role),
    })).filter(item => item.device),
    ...(hardware ? [{ label: 'Delay line', device: hardware }] : []),
  ].filter(({ device }) => !opticConnected(device));
  return (
    <div>
      <div className="laser-optical-table" role="group" aria-label="Layout, top view">
       <div className="laser-table-drawing">
        <svg className="laser-table-path" viewBox="0 0 1000 740" preserveAspectRatio="none" aria-hidden="true">
          <rect x="120" y="20" width="550" height="240" rx="8" className="laser-table-delay-box" />
          <path d="M75 600 H320 V390 M630 390 H820" className="laser-diagram-beam" />
          <path d="M320 390 H630 M820 390 V110 H600 L570 150 L600 190 H925 V600 H500"
            className="laser-diagram-beam laser-table-beam-dashed" />
          <path d="M570 150 L600 110 M570 150 L600 190" className="laser-table-return-mirror" />
          <path d="M180 235 H630 M180 243 H630" className="laser-table-delay-rail" />
          <path d="m 250 592 15 8 -15 8 M312 490 l8 -16 8 16 M770 382 l16 8 -16 8 M600 102 l-16 8 16 8 M800 592 l-16 8 16 8"
            className="laser-diagram-arrows" />
          <line x1="300" y1="620" x2="340" y2="580" className={mirrorClass(1)} data-mirror="M1" />
          <line x1="300" y1="410" x2="340" y2="370" className={mirrorClass(2)} data-mirror="M2" />
          <line x1="800" y1="410" x2="840" y2="370" className={mirrorClass(3)} data-mirror="M3" />
          <line x1="800" y1="90" x2="840" y2="130" className={mirrorClass(4)} data-mirror="M4" />
          <line x1="905" y1="620" x2="945" y2="580" className="laser-table-fixed-mirror" />
        </svg>
        <span className="laser-table-laser">Laser</span>
        {workingPoint && <button type="button" className={'laser-table-working ' + (snapshot.active_point === workingPoint.name ? 'selected' : '')}
          aria-label="Working point preset" aria-pressed={snapshot.active_point === workingPoint.name}
          disabled={disabled || pointDisabled || !onApplyPoint}
          title="Apply Working / open beam preset"
          onClick={() => onApplyPoint(workingPoint)}>Working</button>}
        <DelayLine hardware={hardware} axis={stageAxis} disabled={disabled} onMove={onMoveStage} onStop={onStopStage} />
        {main && <Aperture role={main.role} label="DM" optic={main} x={21} y={81.08} disabled={disabled} onMove={onMoveOptic} />}
        {[[1,'X',34,580/740*100,'above-right'],[1,'Y',30,620/740*100,'below'],
          [2,'Y',34,370/740*100,'above'],[2,'X',30,410/740*100,'left'],
          [3,'X',84,370/740*100,'above-right'],[3,'Y',80,410/740*100,'below'],
          [4,'Y',80,90/740*100,'above'],[4,'X',84,130/740*100,'right']].map(args => axisControl(...args))}
        {[1,2,3,4].map((number) => <span key={number} className="laser-table-mirror-caption"
          style={{left:(number === 4 ? 78 : (number < 3 ? 35 : 85)) + '%', top:({1:81,2:49,3:49,4:19})[number] + '%'}}>M{number}</span>)}
        {apertures.map(({label,optic,x,y}, index) => optic
          ? <Aperture key={label} role={optic.role} label={label} optic={optic} x={x} y={y}
            disabled={disabled} onMove={onMoveOptic} pointButtons={secondPath
              ? (index === 2 ? <>{presets(0)}{presets(1)}</> : null)
              : (index < 2 ? presets(index) : null)} />
          : <span key={label} className="laser-table-context-aperture" style={{left:x + '%',top:y + '%'}}>{label}</span>)}
        {opticFor('HalfWavePlate1') && <Aperture role="HalfWavePlate1" label="λ/2" plate
          optic={opticFor('HalfWavePlate1')} x={70} y={52.7} disabled={disabled} onMove={onMoveOptic} />}
        <Flipper label="S1" optic={opticFor('Shutter1')} x={82} y={33.8} disabled={disabled} onMove={onMoveOptic} />
        <Flipper label="S2" optic={opticFor('Shutter2')} x={59} y={81.08} disabled={disabled} onMove={onMoveOptic} />
       </div>
      </div>
      {connectionIssues.length > 0 && <div className="laser-table-connection-issues" role="status" aria-label="Layout connection issues">
        {connectionIssues.map(({ label, device }) => <div key={label}>
          <strong>{label} unavailable</strong> · {device.device || device.role} · {connectionReason(device)}
        </div>)}
      </div>}
      <label className="laser-table-step">Step
        <select data-help="Set the size of the next mirror adjustment."
          aria-label="Mirror step" value={step} onChange={(event) => setStep(Number(event.target.value))}>
          {[0.5, 1, 2, 5, 10, 15].map((value) => <option key={value} value={value}>{value}</option>)}
        </select>
      </label>
    </div>
  );
};

export default LaserOpticalDiagram;
