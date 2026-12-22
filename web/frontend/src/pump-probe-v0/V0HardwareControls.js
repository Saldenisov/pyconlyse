import { useState } from 'react';
import AndorNewtonClient from '../components/AndorNewtonClient';
import AndorSpectrographClient from '../components/AndorSpectrographClient';
import ElectronicsController from '../components/ElectronicsController';
import VD2PDUControl from '../components/VD2PDUControl';
import '../css/SpectroscopyClients.css';

const PDUS = [
  { label: 'PDU V0', device: 'manip/V0/PDU_VO', server: 'DS_Netio_pdu/1_V0' },
  { label: 'PDU SD1', device: 'manip/SD1/PDU_SD1', server: 'DS_Netio_pdu/3_SD1' },
  { label: 'PDU SD2', device: 'manip/SD2/PDU_SD2', server: 'DS_Netio_pdu/4_SD2' },
];
const KEYSIGHT = { name: 'manip/awg/keysight33509b_laser', class: 'DS_KEYSIGHT_33509B' };

export default function V0HardwareControls({ config, disabled, realTime, stopRealTime }) {
  const [cameraInfo, setCameraInfo] = useState(null);
  const dg645 = config?.dg645_device || 'manip/sync/DG645';
  const ccd = config?.andor_device || 'manip/CR/ANDOR_CCD1';
  const spectrograph = config?.spectrograph_device || 'manip/CR/ANDOR_SHAMROCK1';
  return <section className="pp-hardware-controls" aria-label="V0 hardware controls">
    <VD2PDUControl pdus={PDUS} experiment="V0" disabled={disabled || realTime} compact />
    <div className="pp-instrument-zones">
      <section className="pp-instrument-zone" aria-labelledby="pp-detection">
        <h2 id="pp-detection">Detection</h2>
        <div className="pp-optics-controls">
          <AndorNewtonClient key={ccd} cameraName={ccd} settingsOnly disabled={disabled}
            onInfo={setCameraInfo} beforeStop={realTime ? stopRealTime : undefined} />
          <AndorSpectrographClient key={spectrograph} deviceName={spectrograph} settingsOnly disabled={disabled}
            pauseRequired={realTime || cameraInfo?.isgrabbing === true} />
        </div>
      </section>
      <section className="pp-instrument-zone" aria-labelledby="pp-synchronization">
        <h2 id="pp-synchronization">Synchronization</h2>
        <div className="pp-timing-controls">
          <ElectronicsController key={dg645} device={{ name: dg645, class: 'DS_DG645' }} controlsOnly
            allDelays recallSlot={8} disabled={disabled} />
          <ElectronicsController device={KEYSIGHT} controlsOnly disabled={disabled} />
        </div>
      </section>
    </div>
  </section>;
}
