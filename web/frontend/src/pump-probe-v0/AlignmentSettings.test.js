import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import AlignmentSettings from './AlignmentSettings';
import { fetchWithCsrfToken, fetchWithHardwareApproval } from '../api/csrfRequest';

jest.mock('../api/csrfRequest', () => ({
  fetchWithCsrfToken: jest.fn(), fetchWithHardwareApproval: jest.fn(),
}));

const reply = (value) => Promise.resolve({ ok: true, json: async () => ({ success: true, ...value }) });
const settings = {
  latest: { day: '2026-12-09', id: 'latest' },
  previous: { day: '2026-12-08', id: 'previous', supervision: { Focale: { value: 50, unit: 'A' } } },
  job: { status: 'idle' },
  reference_mm: -30,
};
const history = [
  { day: '2026-12-09', id: 'latest', saved_at: '2026-12-09T15:22:05+01:00' },
  { day: '2026-12-09', id: 'today-earlier', saved_at: '2026-12-09T12:05:04+01:00' },
  { day: '2026-12-08', id: 'previous', saved_at: '2026-12-08T15:11:02+01:00' },
  { day: '2025-12-09', id: 'old', saved_at: '2025-12-09T09:10:01+01:00' },
];

beforeEach(() => {
  jest.clearAllMocks();
  fetchWithCsrfToken.mockImplementation((path) => reply(path.endsWith('/history') ? { presets: history } : settings));
  fetchWithHardwareApproval.mockImplementation(() => reply({}));
});

test('search confirms beam and dispatches the latest preset through hardware authorization', async () => {
  render(<AlignmentSettings enabled onBusyChange={jest.fn()} />);
  expect(await screen.findByText('Last preset · 2026-12-09')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Automatic Search' }));
  const prompt = screen.getByRole('group', { name: 'Confirm Alignment action' });
  expect(within(prompt).getByText(/move the delay line to −30 mm, start Real time/)).toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.click(within(prompt).getByRole('button', { name: 'Confirm search' }));
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith('/api/pump-probe-v0/alignment/settings',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ action: 'search', preset_id: 'latest', include_vi: true }) }));
  await screen.findByText('Last preset · 2026-12-09');
});

test('restore defaults to the last saved point and can select a year-old point', async () => {
  render(<AlignmentSettings enabled onBusyChange={jest.fn()} />);
  await screen.findByText('Last preset · 2026-12-09');
  expect(screen.getByRole('button', { name: 'Automatic Search' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Restore previous' }));
  expect(await screen.findByRole('option', { name: '2026-12-09 · 15:22:05 · Last saved' })).toBeInTheDocument();
  const chooser = screen.getByRole('combobox', { name: 'Saved point' });
  expect(chooser).toHaveValue('latest');
  expect(screen.getByRole('option', { name: '2026-12-09 · 12:05:04' })).toBeInTheDocument();
  fireEvent.change(chooser, { target: { value: 'old' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }));
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith('/api/pump-probe-v0/alignment/settings',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ action: 'restore', preset_id: 'old', include_vi: true }) }));
  await screen.findByText('Last preset · 2026-12-09');
});

test('V0 keeps search, save and restore in the scope toolbar with no implicit command', async () => {
  render(<AlignmentSettings enabled onBusyChange={jest.fn()}
    renderToolbar={actions => <div role="toolbar">{actions}<button>Show all</button></div>} />);
  await screen.findByText('Last preset · 2026-12-09');
  expect(within(screen.getByRole('toolbar')).getAllByRole('button').map(button => button.textContent))
    .toEqual(['Automatic Search', "Save today's settings", 'Restore previous', 'Show all']);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});
