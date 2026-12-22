import React, { useCallback, useEffect, useState } from 'react';
import ITestPSUClient from '../components/ITestPSUClient';
import DSStandaMotorsClient from '../components/DSStandaMotorsClient';
import { resolveDeviceFamily } from '../utils/deviceFamily';
import AlignmentSettings from './AlignmentSettings';
import AlignmentVIControls from './AlignmentVIControls';
import AlignmentRadar from './AlignmentRadar';
import NeutralDensityFilter from '../components/NeutralDensityFilter';
import { DeskIcon } from '../components/VD2DeskGraphics';
import '../components/VD2AlignmentControls.css';
import { ChannelScope } from '../components/AlignmentChannels';
import {isAlignmentLight} from '../components/useAlignmentLightTheme';
import {useOperatorAppearance} from '../components/operatorAppearance';

const wavePlate = 'manip/V0/L-2_1';
const wavePlateLabels = { [wavePlate]: 'λ/2 wave plate' };
const alignmentDevice = 'elyse/pdu/itest';
const dipoleLabels = { dip1: 'Dipole 1', dipole1: 'Dipole 1' };
const equalSetpoints = (before, after) => Object.keys(before).length === Object.keys(after).length
  && Object.keys(before).every(key => before[key] === after[key]);

export default function AlignmentPanel({ children, sampleStage, delayLine, scanning = false }) {
  const account = useOperatorAppearance();
  const lightTheme = isAlignmentLight(account);
  const minimal = Boolean(account && account.theme !== 'classic');
  const [devices, setDevices] = useState([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [alignmentBusy, setAlignmentBusy] = useState(false);
  const [targetBusy, setTargetBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [alignmentSettings, setAlignmentSettings] = useState(null);
  const [itest, setItest] = useState({});
  const [supervision, setSupervision] = useState({});
  const updateItest = useCallback(values => setItest(current => equalSetpoints(current, values) ? current : values), []);
  const updateSupervision = useCallback(
    values => setSupervision(current => equalSetpoints(current, values) ? current : values), [],
  );

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch('/api/devices?probe_state=0&include_dserver=0', {
          signal: controller.signal, credentials: 'include',
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Unable to load iTest devices');
        const names = [...new Set((result.devices || [])
          .filter(device => !String(device.name).startsWith('dserver/')
            && resolveDeviceFamily(device) === 'itest_psu')
          .map(device => device.name))];
        if (!controller.signal.aborted) setDevices(names);
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause.message);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    load();
    return () => controller.abort();
  }, []);

  return <section className={`pp-alignment${minimal ? ' pp-modern' : ''}${lightTheme ? ' is-light' : ''}`} aria-label="V0 Alignment">
    <div className="pp-alignment-layout">
      <div className="pp-alignment-monitor">
        {children}
        <div className="pp-alignment-motion">
          {sampleStage}
          {delayLine}
          <NeutralDensityFilter compact readOnly={scanning || alignmentBusy} />
        </div>
        <AlignmentRadar itest={itest} supervision={supervision} settings={alignmentSettings} />
      </div>
      <aside className="pp-alignment-magnets" aria-label="iTest PSU">
        <AlignmentSettings enabled={devices.some(name => name.toLowerCase() === alignmentDevice)}
          renderToolbar={actions => <ChannelScope expanded={expanded} onChange={setExpanded} disabled={targetBusy}>
            {actions}
          </ChannelScope>}
          scanning={scanning || targetBusy} onBusyChange={setAlignmentBusy} onSettingsChange={setAlignmentSettings} />
        <div className="pp-magnet-pair">
        <div className="pp-itest-bank">
        {loading && <p role="status">Loading V0 iTest channels…</p>}
        {error && <p role="alert">{error}</p>}
        {!loading && !error && !devices.length && <p>No iTest device is registered.</p>}
        {devices.map(name => <ITestPSUClient key={name} deviceName={name} fixedTab="V0" compact
          alignmentTitle={<><DeskIcon name="magnet" />V0 · iTest magnets</>}
          showAllSlots={expanded} minimal={minimal}
          readOnly={alignmentBusy} extraSlotNames={name.toLowerCase() === alignmentDevice ? dipoleLabels : undefined}
          onSetpointsChange={name.toLowerCase() === alignmentDevice ? updateItest : undefined} />)}
        </div>
        <AlignmentVIControls minimal={minimal} expanded={expanded} readOnly={alignmentBusy || scanning} onSetpointsChange={updateSupervision}
          onTargetBusy={setTargetBusy} />
        </div>
        <section aria-label="λ/2 wave plate">
          <DSStandaMotorsClient motorOverride={[wavePlate]} motorLabels={wavePlateLabels} compact />
        </section>
      </aside>
    </div>
  </section>;
}
