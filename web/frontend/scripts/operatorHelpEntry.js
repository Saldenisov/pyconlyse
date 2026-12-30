import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import '../src/index.css';
import '../src/css/styles.css';
import '../src/css/ExperimentPreparation.css';
import ExperimentHelp from '../src/ExperimentHelp';
import PumpProbeHelp from '../src/components/PumpProbeHelp';

createRoot(document.getElementById('root')).render(
  <MemoryRouter><PumpProbeHelp as="div"><ExperimentHelp offline /></PumpProbeHelp></MemoryRouter>
);
