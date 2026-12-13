import React from 'react';
import { act, fireEvent, queryHelpers, render, screen, within } from '@testing-library/react';
import { AcquisitionWatchdog, MachineFrequency, acquisitionLinkState, frequencyReadback } from './SupervisionHeader';
import Elyse from './Elyse';

jest.mock('./api/supervisionCounterClient', () => ({
  supervisionCounterClient: {
    synchronization: async () => ({
      schema_version: 1, owner: 'supervision', available: false, read_only: true,
      hardware_acknowledged: false, age_seconds: null, values: null,
    }),
  },
}));

const videoClient = { subscribe: () => () => {} };

function fixture() {
  const record = { data: Array(33).fill(0), age_seconds: 0.1, stale: false,
    error: { status: false, code: 0 }, lv_type: { type: 'Cluster', name: 'C10-11 NI6602',
      fields: Array(33).fill({ type: 'DBL' }) } };
  record.data[3] = 181000;
  return { payload: { schema_version: 1, execution_allowed: false, quality: 'FRESH', server_state: 'ON',
    stale_after_seconds: 2, expected_banks: ['C1011NI6602'], error_banks: [],
    snapshot: { receiver_session: 'receiver-one', received_this_process: 27,
      publications: { C1011NI6602: record } } }, failure: '', elapsed: 0 };
}

function coolingFixture(extra = {}) {
  return { payload: { cooling_safety: { schema_version: 1, active: false, quality: 'FRESH',
    circuits: [], stop_state: 'NONE', automatic_stop_available: false, journal: [], ...extra } },
  failure: '', elapsed: 0 };
}

test('a concrete bank read error makes a connected receiver red and names original code/source', () => {
  const t = fixture();
  t.payload.snapshot.publications.C1011NI6602.error = { status: false, code: -200, source: 'NI read timeout' };
  render(<AcquisitionWatchdog telemetry={t} />);
  const watchdog = screen.getByRole('status', { name: 'Watchdog Acquisition' });
  expect(watchdog).toHaveClass('elyse-watchdog--connected', 'elyse-watchdog--fault');
  expect(watchdog).toHaveTextContent('C1011NI6602 : erreur de lecture (-200) · NI read timeout');
});

test('one stale bank makes the watchdog orange even when other packets still arrive', () => {
  const t = fixture();
  t.payload.snapshot.publications.C3_IN_DIO96 = { age_seconds: 4, stale: true, error: { status: false, code: 0 } };
  render(<AcquisitionWatchdog telemetry={t} />);
  const watchdog = screen.getByRole('status', { name: 'Watchdog Acquisition' });
  expect(watchdog).toHaveClass('elyse-watchdog--connected', 'elyse-watchdog--warning');
  expect(watchdog).toHaveTextContent('C3_IN_DIO96 : données périmées');
});

test('cooling red indication survives failed source reads without claiming physical water loss', () => {
  const cooling = coolingFixture({ active: true, circuits: [{ circuit: 'CANON', causes: [{ signal: '220V', raw: true }] }],
    countdown_required: false, confirmation_required: false });
  cooling.failure = 'bridge offline';
  render(<AcquisitionWatchdog telemetry={fixture()} cooling={cooling} />);
  const watchdog = screen.getByRole('status', { name: 'Watchdog Acquisition' });
  expect(watchdog).toHaveClass('elyse-watchdog--fault');
  expect(watchdog).toHaveTextContent('bridge offline');
  expect(watchdog).toHaveTextContent('CANON : signal refroidissement rouge (220V)');
  expect(watchdog).toHaveAttribute('title', expect.stringContaining('Arrêt automatique indisponible'));
  expect(watchdog).not.toHaveTextContent('PERTE DE CIRCULATION');
  expect(watchdog).not.toHaveAttribute('title', expect.stringContaining('COUNTDOWN'));
});

test('old journal events do not make a currently healthy observation red', () => {
  render(<AcquisitionWatchdog telemetry={fixture()} cooling={coolingFixture({
    journal: [{ kind: 'CIRCULATION_LOST', observed_utc: '2026-10-22T18:36:56Z' }] })} />);
  const watchdog = screen.getByRole('status', { name: 'Watchdog Acquisition' });
  expect(watchdog).toHaveTextContent('Watchdog Acquisition : connecté');
  expect(watchdog).not.toHaveClass('elyse-watchdog--fault', 'elyse-watchdog--warning');
  expect(watchdog).not.toHaveTextContent('CIRCULATION_LOST');
});

test('unread Python inputs are orange and keep their original indication code', () => {
  const t = fixture();
  t.payload.snapshot.publications.C3_IN_DIO96 = { data: null, stale: true, age_seconds: 5,
    error: { status: true, code: -80001, source: 'PYTHON_INPUTS_NOT_CURRENT' } };
  render(<AcquisitionWatchdog telemetry={t} />);
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveClass('elyse-watchdog--warning');
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveTextContent('entrées non lues (-80001)');
});

test('archive failure is visible in watchdog without displaying the history', () => {
  const cooling = coolingFixture();
  cooling.payload.archive_error = 'disk full';
  render(<AcquisitionWatchdog telemetry={fixture()} cooling={cooling} />);
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveTextContent('Archivage Web : disk full');
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveClass('elyse-watchdog--fault');
});

test('all alarm details stay in journal tab and both views share one cooling poller', async () => {
  jest.useFakeTimers();
  const t = fixture();
  const cooling = coolingFixture({ active: true, countdown_required: false, confirmation_required: false,
    circuits: [{ circuit: 'CANON', causes: [{ signal: '220V', raw: true }] }] });
  const client = { telemetry: jest.fn().mockResolvedValue(t.payload),
    coolingSafety: jest.fn().mockResolvedValue(cooling.payload),
    snapshot: jest.fn().mockResolvedValue({ dps_fields: [], pages: {}, display_fields: {} }),
    errorJournal: jest.fn().mockResolvedValue({ storage: 'server_sqlite', events: [], days: [], sources: [],
      observed_utc: '2026-10-26T12:00:00Z' }), replay: jest.fn() };
  try {
    const view = render(<Elyse client={client} videoClient={videoClient} />);
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveTextContent('CANON');
    const coolingAlarm = () => queryHelpers.queryByAttribute('class', document.body, /(?:^|\s)cooling-alarm(?:\s|$)/);
    expect(coolingAlarm()).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Alarme circulation refroidissement')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ouvrir le journal des alarmes' }));
    await act(async () => { await Promise.resolve(); });
    const panel = screen.getByRole('tabpanel', { name: 'Journal des alarmes' });
    expect(within(panel).getByRole('alert', { name: 'Alarme circulation refroidissement' })).toHaveTextContent('CANON');
    expect(within(panel).getByRole('region', { name: 'Problèmes observés actuellement' })).toHaveTextContent('220V');
    expect(client.coolingSafety).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('tab', { name: 'Modulateur', exact: true }));
    expect(coolingAlarm()).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Alarme circulation refroidissement')).not.toBeInTheDocument();
    expect(client.coolingSafety).toHaveBeenCalledTimes(1);
    expect(client.replay).not.toHaveBeenCalled();
    view.unmount();
    expect(client.coolingSafety.mock.calls[0][0].aborted).toBe(true);
  } finally { jest.useRealTimers(); }
});

test('watchdog indicates packet reception, never a receiver ON flag alone or equipment readiness', () => {
  const t = fixture();
  const view = render(<AcquisitionWatchdog telemetry={t} />);
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveClass('elyse-watchdog--connected');
  expect(acquisitionLinkState({ ...t, elapsed: 1.9 })).toBe('STALE');
  expect(acquisitionLinkState({ ...t, failure: 'offline' })).toBe('UNAVAILABLE');
  t.payload.snapshot.publications.C1011NI6602.error.code = 5;
  expect(acquisitionLinkState(t)).toBe('CONNECTED'); // transport, not instrument status
  t.payload.snapshot.publications.C1011NI6602.stale = true;
  view.rerender(<AcquisitionWatchdog telemetry={t} />);
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveClass('elyse-watchdog--stale');
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveTextContent('données périmées');
  expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).not.toHaveTextContent('déconnecté');
  t.payload.snapshot.publications = {};
  expect(acquisitionLinkState(t)).toBe('WAITING');
  t.payload.server_state = 'FAULT';
  expect(acquisitionLinkState(t)).toBe('UNAVAILABLE');
});

test.each([NaN, Infinity, -1, undefined])('rejects invalid packet age %s', (age) => {
  const t = fixture(); t.payload.snapshot.publications.C1011NI6602.age_seconds = age;
  expect(acquisitionLinkState(t)).toBe('STALE');
});

test('frequency choices match native sparse ring and a user choice remains only a local draft', () => {
  const t = fixture();
  render(<MachineFrequency telemetry={t} />);
  const select = screen.getByRole('combobox', { name: 'Fréquence machine' });
  expect(select).toHaveValue('181000');
  expect(within(select).getAllByRole('option').map((option) => option.textContent))
    .toEqual(['—', '0,2 Hz', '0,5 Hz', '1 Hz', '2 Hz', '5 Hz', '10 Hz', '25 Hz', '50 Hz']);
  fireEvent.change(select, { target: { value: '81000' } });
  expect(select).toHaveValue('81000');
  expect(screen.getByText('Fréquence machine · brouillon')).toBeInTheDocument();
  expect(t.payload.snapshot.publications.C1011NI6602.data[3]).toBe(181000);
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
});

test('stale or unmatched configured timing never becomes a measured frequency or a saved default', () => {
  const t = fixture();
  expect(frequencyReadback({ ...t, elapsed: 2 })).toBe('');
  t.payload.snapshot.publications.C1011NI6602.data[3] = 17;
  expect(frequencyReadback(t)).toBe('');
  render(<MachineFrequency telemetry={t} />);
  expect(screen.getByRole('combobox', { name: 'Fréquence machine' })).toHaveValue('');
  expect(screen.queryByText('Fréquence mesurée')).not.toBeInTheDocument();
});

test('one poller feeds header, display tabs and raw telemetry, and expires without user clicks', async () => {
  jest.useFakeTimers();
  const t = fixture();
  const client = { telemetry: jest.fn().mockResolvedValueOnce(t.payload).mockImplementation(() => new Promise(() => {})),
    snapshot: jest.fn().mockResolvedValue({ dps_fields: [], pages: {}, display_fields: {} }),
    replay: jest.fn(), stageIntent: jest.fn(), submitIntent: jest.fn() };
  try {
    const view = render(<Elyse client={client} videoClient={videoClient} />);
    await screen.findByText('Watchdog Acquisition : connecté');
    expect(screen.queryByRole('group', { name: 'Mode affichage' })).not.toBeInTheDocument();
    expect(screen.queryByText('Mesures en direct')).not.toBeInTheDocument();
    expect(screen.queryByText('Modèles hors ligne')).not.toBeInTheDocument();
    expect(screen.queryByText(/TÉLÉMÉTRIE XP → EVEREST/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Fréquence machine' }), { target: { value: '81000' } });
    expect(screen.getByText('Fréquence machine · brouillon')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Modulateur', exact: true }));
    fireEvent.click(screen.getByRole('tab', { name: 'Télémétrie 10.20.30.10', exact: true }));
    expect(client.telemetry).toHaveBeenCalledTimes(1);
    await act(async () => { jest.advanceTimersByTime(2250); });
    expect(screen.getByRole('status', { name: 'Watchdog Acquisition' })).toHaveClass('elyse-watchdog--stale');
    expect(client.telemetry).toHaveBeenCalledTimes(2);
    expect(client.replay).not.toHaveBeenCalled();
    expect(client.stageIntent).not.toHaveBeenCalled();
    expect(client.submitIntent).not.toHaveBeenCalled();
    view.unmount();
    expect(client.telemetry.mock.calls[1][0].aborted).toBe(true);
  } finally { jest.useRealTimers(); }
});
