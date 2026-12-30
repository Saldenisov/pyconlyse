import { useState } from 'react';
import LaserPointingController from '../components/LaserPointingController';

const alignmentViews = [
  { id: 'od', label: 'Optical Density Alignment' },
  { id: 'laser', label: 'Laser Alignment' },
];

const pointingViews = [
  { id: 'cam1', label: 'Laser Pointing 1', device: 'manip/V0/LaserPointing-Cam1' },
  { id: 'cam2', label: 'Laser Pointing 2', device: 'manip/V0/LaserPointing-Cam2' },
];

function AlignmentTabs({ group, label, tabs, active, onChange }) {
  const onKeyDown = event => {
    const index = tabs.findIndex(tab => tab.id === active);
    const next = {
      ArrowLeft: tabs[(index + tabs.length - 1) % tabs.length].id,
      ArrowRight: tabs[(index + 1) % tabs.length].id,
      Home: tabs[0].id,
      End: tabs[tabs.length - 1].id,
    }[event.key];
    if (!next) return;
    event.preventDefault();
    onChange(next);
    document.getElementById(`${group}-tab-${next}`)?.focus();
  };
  return <div className="pp-view-tabs pp-alignment-tabs" role="tablist" aria-label={label}
    onKeyDown={onKeyDown}>
    {tabs.map(({ id, label }) => <button data-help="Switch between OD alignment and the laser pointing tools."
      key={id} type="button" role="tab" id={`${group}-tab-${id}`}
      aria-controls={`${group}-panel-${id}`} aria-selected={active === id} tabIndex={active === id ? 0 : -1}
      onClick={() => onChange(id)}>{label}</button>)}
  </div>;
}

export default function V0AlignmentTabs({ children }) {
  const [view, setView] = useState('od');
  const [pointing, setPointing] = useState('cam1');

  return <>
    <div className="pp-alignment-switches">
    <AlignmentTabs group="pp-align" label="Alignment modes" tabs={alignmentViews} active={view} onChange={setView} />
    {view==='laser' && <AlignmentTabs group="pp-pointing" label="Laser pointing controllers" tabs={pointingViews}
      active={pointing} onChange={setPointing} />}
    </div>
    <div role="tabpanel" id="pp-align-panel-od" aria-labelledby="pp-align-tab-od" hidden={view !== 'od'}>
      {view === 'od' && children}
    </div>
    <div role="tabpanel" id="pp-align-panel-laser" aria-labelledby="pp-align-tab-laser" hidden={view !== 'laser'}>
      {view === 'laser' && <>
        {pointingViews.map(({ id, device }) => <div key={id} className="pp-pointing-controller"
          role="tabpanel" id={`pp-pointing-panel-${id}`}
          aria-labelledby={`pp-pointing-tab-${id}`} hidden={pointing !== id}>
          {pointing === id && <LaserPointingController deviceName={device} compact />}
        </div>)}
      </>}
    </div>
  </>;
}
