import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import AcquisitionCommands, { AcquisitionCommand, COMMAND_INTENTS_KEY } from './AcquisitionCommands';
import { HighTensionPanel } from './SupervisionControlPanels';

beforeEach(() => { window.sessionStorage.clear(); });

beforeAll(() => {
  Object.defineProperty(window, 'crypto', { configurable: true,
    value: { getRandomValues: (buffer) => { buffer.fill(37); return buffer; } } });
});

const state = (change = {}) => ({ session_id: 'a'.repeat(32), revision: 7, source_selected: true,
  state: 'RUNNING', capabilities: { 'modulator.general.start': { enabled: true } }, commands: [], ...change });
function setup(value = state()) {
  const client = { controlState: jest.fn().mockResolvedValue(value), command: jest.fn().mockResolvedValue({ receipt: { outcome: 'QUEUED' } }) };
  const view = render(<AcquisitionCommands client={client}>
    <AcquisitionCommand operation="modulator.general.start" name="Marche GENERAL · commande désactivée">M</AcquisitionCommand>
    <AcquisitionCommand name="Unsupported">X</AcquisitionCommand>
  </AcquisitionCommands>);
  return { client, ...view };
}

test('only server-permitted commands enable; explicit confirmation, no optimistic equipment state', async () => {
  const { client } = setup();
  const button = await screen.findByRole('button', { name: 'Marche GENERAL' });
  expect(button).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Unsupported' })).toBeDisabled();
  expect(client.command).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(screen.getByRole('dialog')).toHaveTextContent('CANON et SECTION confirmée pendant 2 s');
  expect(screen.getByRole('button', { name: 'Annuler' })).toHaveFocus();
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }));
  await waitFor(() => expect(client.command).toHaveBeenCalledTimes(1));
  expect(client.command.mock.calls[0][0]).toEqual(expect.objectContaining({
    operation: 'modulator.general.start', session_id: 'a'.repeat(32), expected_revision: 7, operator_confirmed: true, value: null,
  }));
  expect(client.command.mock.calls[0][0].command_id).toMatch(/^[a-f0-9]{32}$/);
  expect(screen.queryByLabelText('Alertes commandes Acquisition')).not.toBeInTheDocument();
});

test('cancel and escape never submit', async () => {
  const { client } = setup();
  fireEvent.click(await screen.findByRole('button', { name: 'Marche GENERAL' }));
  fireEvent.click(screen.getByRole('button', { name: 'Annuler' }));
  fireEvent.click(screen.getByRole('button', { name: 'Marche GENERAL' }));
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(client.command).not.toHaveBeenCalled();
});

test('a correlated reply with an unverified journal write retains the local dispatch fence', async () => {
  const { client } = setup();
  client.command.mockResolvedValue({
    receipt: { outcome: 'QUEUED' },
    receipt_storage: 'unverified',
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Marche GENERAL' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }));
  expect(await screen.findByText(/enregistrement du résultat non confirmé/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^Marche GENERAL/ })).toBeDisabled();
  expect(client.command).toHaveBeenCalledTimes(1);
});

test('LabVIEW mode submits normally without displaying readiness or routine receipts', async () => {
  const { client } = setup(state({ source_mode: 'LABVIEW_VI', state: 'VI_BRIDGE_READY',
    supervision_access: { unlocked: true },
    commands: [
      { operation: 'cooling.canon.decrease', session_id: 'a'.repeat(32), outcome: 'DISPATCHED' },
      { operation: 'cooling.canon.decrease', session_id: 'a'.repeat(32), outcome: 'REJECTED' },
    ],
  }));
  client.command.mockResolvedValue({ receipt: { outcome: 'DISPATCHED', hardware_acknowledged: false } });
  const button = await screen.findByRole('button', { name: 'Marche GENERAL' });
  expect(button.title).toMatch(/SuperVision LabVIEW/);
  fireEvent.click(button);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await waitFor(() => expect(button).toBeEnabled());
  expect(screen.queryByLabelText('Alertes commandes Acquisition')).not.toBeInTheDocument();
  expect(screen.queryByText(/VI_BRIDGE_READY|cooling\.canon\.decrease/)).not.toBeInTheDocument();
  expect(client.command).toHaveBeenCalledTimes(1);
});

test('a locked SuperVision console disables commands even with an enabled capability', async () => {
  const { client } = setup(state({ source_mode: 'LABVIEW_VI', supervision_access: { unlocked: false } }));
  const button = await screen.findByRole('button', { name: /Marche GENERAL/ });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(client.command).not.toHaveBeenCalled();
});

test.each(['canon', 'section'])('unlocked SuperVision %s arrow sends one step directly and refreshes controls', async (circuit) => {
  const operation = `cooling.${circuit}.increase`;
  const value = state({ source_mode: 'LABVIEW_VI', supervision_access: { unlocked: true },
    capabilities: { [operation]: { enabled: true } } });
  let complete;
  const client = { controlState: jest.fn().mockResolvedValue(value),
    command: jest.fn(() => new Promise((resolve) => { complete = resolve; })) };
  render(<AcquisitionCommands client={client}>
    <AcquisitionCommand operation={operation} name="Augmenter consigne" />
  </AcquisitionCommands>);
  const button = await screen.findByRole('button', { name: 'Augmenter consigne' });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(button).toBeDisabled();
  expect(screen.queryByLabelText('Alertes commandes Acquisition')).not.toBeInTheDocument();
  fireEvent.click(button);
  expect(client.command).toHaveBeenCalledTimes(1);
  expect(client.command.mock.calls[0][0]).toMatchObject({ operation, value: null, operator_confirmed: true });
  await act(async () => complete({ receipt: { outcome: 'DISPATCHED' } }));
  expect(client.controlState).toHaveBeenCalledTimes(2);
  expect(button).toBeEnabled();
});

test.each([['Augmenter', 'increase', '> HT'], ['Diminuer', 'decrease', '< HT']])(
  'the HT arrow %s sends the named event through the VI backend', async (label, direction, field) => {
  const operation = `ht_voltage.${direction}`;
  const value = state({ source_mode: 'LABVIEW_VI',
    supervision_access: { available: true, unlocked: true }, capabilities: {
      [operation]: { enabled: true, configured: true, group: 'HT',
        field, takes_value: false, value_kind: 'boolean' },
    } });
  const client = { controlState: jest.fn().mockResolvedValue(value),
    command: jest.fn().mockResolvedValue({ receipt: { outcome: 'DISPATCHED' } }) };
  render(<AcquisitionCommands client={client}><HighTensionPanel
    telemetry={{ payload: {}, elapsed: 0, failure: '' }} /></AcquisitionCommands>);
  fireEvent.click(await screen.findByRole('button', { name: `${label} Consigne HT` }));
  expect(screen.queryByRole('combobox', { name: 'Équipement' })).not.toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: 'Commande' })).not.toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await waitFor(() => expect(client.command).toHaveBeenCalledTimes(1));
  expect(client.command.mock.calls[0][0]).toEqual(expect.objectContaining({
    operation, value: null, operator_confirmed: true,
  }));
  expect(screen.getByLabelText('Consigne HT · lecture')).toHaveTextContent('—');
  });

test('lost response is never retried automatically', async () => {
  const { client } = setup();
  client.command.mockRejectedValue(new Error('reply lost'));
  fireEvent.click(await screen.findByRole('button', { name: 'Marche GENERAL' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }));
  expect(await screen.findByRole('status')).toHaveTextContent('Aucun renvoi automatique');
  expect(client.command).toHaveBeenCalledTimes(1);
});

test('persisted unknown command is displayed, never submitted on mount', async () => {
  const { client } = setup(state({ capabilities: {}, commands: [{ operation: 'chauffage.start', outcome: 'INDETERMINATE' }] }));
  expect(await screen.findByText(/Ne pas renvoyer la commande/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Marche GENERAL/ })).toBeDisabled();
  expect(client.command).not.toHaveBeenCalled();
});

test.each([
  ['ordinary null', false, 'null', true],
  ['ordinary finite number', false, '12.5', false],
  ['ordinary boolean', false, 'true', false],
  ['ordinary 512-character string', false, JSON.stringify('a'.repeat(512)), false],
  ['VI finite number', true, '12.5', true],
  // JSON.parse reads 1e309 as Infinity. JSON.stringify would store Infinity as null.
  ['VI nonfinite number', true, '1e309', false],
  ['VI true', true, 'true', true],
  ['VI false', true, 'false', true],
  ['VI 512-character string', true, JSON.stringify('a'.repeat(512)), true],
  ['VI 513-character string', true, JSON.stringify('a'.repeat(513)), false],
])('validates persisted %s through the command ledger', async (_label, viValue, valueJson, accepted) => {
  window.sessionStorage.setItem(COMMAND_INTENTS_KEY, `{
    "schema_version": 1,
    "intents": [{
      "command_id": "${'b'.repeat(32)}",
      "session_id": "${'a'.repeat(32)}",
      "expected_revision": 7,
      "operation": "modulator.general.start",
      "vi_value": ${viValue},
      "value": ${valueJson}
    }],
    "stop_intent": null,
    "error": ""
  }`);

  const { client } = setup(viValue ? state({
    source_mode: 'LABVIEW_VI', supervision_access: { unlocked: true },
  }) : state());
  expect(await screen.findByRole('alert')).toHaveTextContent(
    accepted ? 'Intention non résolue' : 'Historique local illisible'
  );
  expect(screen.getByRole('button', { name: /Marche GENERAL/ })).toBeDisabled();
  expect(client.command).not.toHaveBeenCalled();
});

test('runtime revision changing while dialog is open requires fresh confirmation', async () => {
  jest.useFakeTimers();
  try {
    const { client } = setup();
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: 'Marche GENERAL' }));
    client.controlState.mockResolvedValue(state({ revision: 8 }));
    await act(async () => { jest.advanceTimersByTime(1000); });
    fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }));
    expect(client.command).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('modifié ou périmé');
  } finally { jest.useRealTimers(); }
});
