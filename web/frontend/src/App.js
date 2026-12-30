// App.js
import React from 'react';
import './css/styles.css'; // Import your CSS file
import Navbar from './Navbar';  // Import the Navbar component
import Home from './Home';
import Dashboard from './Dashboard';
import Settings from './Settings';
import Equipment from './Equipment';
import TopasControl from './TopasControl';
import Elyse from "./Elyse";
// The plot-heavy routes share global styles with other pages. Keep the
// existing cascade in the entry bundle regardless of navigation order.
import './css/TreatmentPreviewPlots.css';
import './plotNavigation.css';
import './css/TopSection.css';
import './SkanaPanel.css';
import './components/TreatmentFileDetails.css';
import './css/DataWindowVD2.css';
import './components/ServerSessionPicker.css';
import './css/datatreatment.css';
import StandaMotorsExample from './StandaMotorsExample';
import DeviceClients from './DeviceClients';
import PDUClients from './PDUClients';
import MagnetsClients from './MagnetsClients';
import CamerasClients from './CamerasClients';
import SpectroscopyClients from './SpectroscopyClients';
import DAQmxClients from './DAQmxClients';
import './css/VacuumClients.css';
import LaserPointingClients from './LaserPointingClients';
import ElectronicsClients from './ElectronicsClients';
import './pump-probe-v0/ReferenceQuality.css';
import './components/VD2SampleLayout.css';
import './pump-probe-v0/CurrentMonitor.css';
import './components/AlignmentChannels.css';
import './components/NeutralDensityFilter.css';
import './components/VD2AlignmentControls.css';
import './components/VD2ServerActions.css';
import './components/VD2PDUControl.css';
import PumpProbeHelp from './components/PumpProbeHelp';
import './pump-probe-v0/TreatmentPanel.css';
import './pump-probe-v0/RealZeroCalibration.css';
import './css/PumpProbeV0.css';
import PumpProbeVD2 from './PumpProbeVD2';
import VD2ArduinoPage from './VD2ArduinoPage';
import ZaberStagePage from './ZaberStagePage';
import { NeutralDensityPage } from './components/NeutralDensityFilter';
import ExperimentPreparation from './ExperimentPreparation';
import ExperimentHelp from './ExperimentHelp';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';

function deferredPage(label, load) {
  // Keep navigation usable if a deploy retired an old chunk. Never reload
  // automatically while an operator may have other work in progress.
  const Page = React.lazy(() => load().catch(() => ({
    default: () => (
      <div role="alert">
        Could not load {label}. <button data-help="Reload Web to fetch the current version. Unsaved changes on this page may be lost."
          type="button" onClick={() => window.location.reload()}>Reload page</button>
      </div>
    ),
  })));
  return function DeferredPage() {
    return (
      <React.Suspense fallback={<div role="status">Loading {label}…</div>}>
        <Page />
      </React.Suspense>
    );
  };
}

const DataTreatment = deferredPage('Data Treatment', () => import(/* webpackChunkName: "treatment" */ './DataTreatment'));
const VacuumClients = deferredPage('Vacuum', () => import(/* webpackChunkName: "vacuum" */ './VacuumClients'));
const PumpProbeV0 = deferredPage('Pump-Probe V0', () => import(/* webpackChunkName: "v0" */ './PumpProbeV0'));

function App() {
  return (
    <Router>
      <PumpProbeHelp as="div">
        <Navbar />
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/equipment" element={<Equipment />} />
          <Route path="/topas" element={<TopasControl />} />
          <Route path="/elyse" element={<Elyse />} />
          <Route path="/datatreatment" element={<DataTreatment />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/standa-motors" element={<StandaMotorsExample />} />
          <Route path="/device-clients" element={<DeviceClients />} />
          <Route path="/pdu-clients" element={<PDUClients />} />
          <Route path="/magnets-clients" element={<MagnetsClients />} />
          <Route path="/cameras-clients" element={<CamerasClients />} />
          <Route path="/spectroscopy-clients" element={<SpectroscopyClients />} />
          <Route path="/daqmx-clients" element={<DAQmxClients />} />
          <Route path="/vacuum-clients" element={<VacuumClients />} />
          <Route path="/laser-pointing-clients" element={<LaserPointingClients />} />
          <Route path="/electronics-clients" element={<ElectronicsClients />} />
          <Route path="/pump-probe-v0" element={<PumpProbeV0 />} />
          <Route path="/pump-probe-vd2" element={<PumpProbeVD2 />} />
          <Route path="/pump-probe-vd2/arduino" element={<VD2ArduinoPage />} />
          <Route path="/zaber-stage" element={<ZaberStagePage />} />
          <Route path="/neutral-density-filter" element={<NeutralDensityPage />} />
          <Route path="/experiment-preparation" element={<ExperimentPreparation />} />
          <Route path="/help" element={<ExperimentHelp />} />
          {/* Fallback route */}
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </PumpProbeHelp>
    </Router>
  );
}

export default App;
