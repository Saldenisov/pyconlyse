import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ExperimentHelp from '../ExperimentHelp';
import HelpLink, { errorTopic } from './HelpLink';
import MeasurementChecklist, { destinationChecks } from './MeasurementChecklist';

const examples = {
  vd2: {
    'vd2-connection': 'Tango disconnected',
    'vd2-simmer': 'VD2 lamp gate lost glow',
    'vd2-kymera': 'Initializing Kymera timed out',
    'vd2-timing': 'DG645 unavailable',
    'vd2-plan-check': 'Review the interrupted plan',
    'vd2-folder-check': 'Select a folder',
    'vd2-shutter': 'Shutter check failed',
    'vd2-dark-image': 'No live frame',
    'vd2-photodiode-check': 'Photodiode scope unavailable',
    'vd2-mirror': 'Mirror error',
    'vd2-fluo-bruit': 'No matching project Bruit',
    'vd2-fluo-record': 'Fluorescence unavailable',
    'vd2-phases': 'Invalid Frames / HIS',
    'vd2-background': 'Bruit does not match',
    'vd2-reference-check': 'Spectral reference unavailable',
    'vd2-disabled': 'Do Measurement disabled',
    'vd2-faults': 'Unexpected error',
  },
  v0: {
    'v0-owis': 'OWIS ownership lock unavailable',
    'v0-hardware': 'DG645 unavailable',
    'v0-scan-check': 'Invalid quality threshold',
    'v0-resume': 'Scan interrupted',
    'v0-folder-check': 'Select a folder',
    'v0-faults': 'Unexpected error',
  },
  treatment: {
    'treatment-access': 'HTTP 401',
    'treatment-path': 'Folder outside allowed root',
    'treatment-input': 'Manifest input changed',
    'treatment-cleaning': 'Cleaning preview is stale',
    'treatment-reference': 'Missing reference',
    'treatment-output': 'DAT export failed',
    'treatment-signal': 'Incompatible axes',
    'treatment-problems': 'Unexpected error',
  },
  elyse: {
    'elyse-ledger': 'VI_COMMAND_LEDGER_FULL',
    'elyse-telemetry': 'Stale telemetry',
    'elyse-ack': 'Missing ACK',
    'elyse-status': 'Unexpected error',
  },
};

test('recovery links resolve in the guide, open a collapsed step and follow a second fragment', () => {
  window.history.replaceState(null, '', '/help#vd2-simmer');
  try {
    render(<MemoryRouter><ExperimentHelp offline /></MemoryRouter>);
    for (const [area, topics] of Object.entries(examples)) {
      for (const [id, message] of Object.entries(topics)) {
        expect(errorTopic(area, message)).toBe(id);
        expect(document.getElementById(id)).toBeInTheDocument();
      }
    }
    expect(document.querySelector('#vd2-simmer summary')).toHaveFocus();
    expect(document.getElementById('vd2-simmer')).toHaveAttribute('open');
    window.history.replaceState(null, '', '/help#elyse-ledger');
    fireEvent(window, new Event('hashchange'));
    expect(document.querySelector('#elyse-ledger summary')).toHaveFocus();
    expect(document.getElementById('elyse-ledger')).toHaveAttribute('open');
  } finally {
    window.history.replaceState(null, '', '/');
  }
});

test('a recovery link preserves the workspace without including a server path or a sample name', () => {
  render(<HelpLink area="vd2" message="Folder error in E:/project/private-sample" />);
  const link = screen.getByRole('link', {name:'Help'});
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  expect(link).toHaveAttribute('href', '/help#vd2-folder-check');
});

test('the checklist reads current values and stays open while a mistake is corrected', () => {
  const view = sample => <MeasurementChecklist mode="V0" checks={destinationChecks('E:/project', sample, 'v0-folder-check')}>
    Check positions.
  </MeasurementChecklist>;
  const { rerender } = render(view('  '));
  expect(screen.getByText('1 to review').closest('details')).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Before measurement'));
  expect(screen.getByRole('link', { name: 'Help for Sample' })).toHaveAttribute('href', '/help#v0-folder-check');
  rerender(view('Water'));
  expect(screen.getByText('Review setup').closest('details')).toHaveAttribute('open');
  expect(screen.getByText(/Water/)).toBeVisible();
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.queryByRole('button')).toBeNull();
});
