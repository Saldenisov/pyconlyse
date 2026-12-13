import { render, screen } from '@testing-library/react';
import HT from './HT';
import Fluides from './Fluides';
import Modulator from './Modulator';
import Synchronization from './Synchronization';
import NetioExample from '../components/NetioExample';

jest.mock('../components/DSNetioPDUClient', () => ({ deviceNames }) => (
  <ul>{deviceNames.map(name => <li key={name}>{name}</li>)}</ul>
));

test('HT keeps the voltage display and modulator controls distinct', () => {
  render(<HT />);
  expect(screen.getByRole('heading', { name: 'Consigne HV' })).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Impulsions modulateur' })).toBeVisible();
  expect(screen.getAllByRole('button', { name: 'MARCHE' })).toHaveLength(2);
  expect(screen.getAllByRole('button', { name: 'ARRET' })).toHaveLength(2);
});

test('cooling exposes both temperature adjustments', () => {
  render(<Fluides />);
  expect(screen.getByRole('heading', { name: /CANON et de la SECTION/ })).toBeVisible();
  expect(screen.getAllByRole('button', { name: '«' })).toHaveLength(2);
  expect(screen.getAllByRole('button', { name: '»' })).toHaveLength(2);
});

test('each modulator mode has a matching stop control and one shared reset', () => {
  render(<Modulator />);
  expect(screen.getAllByTitle('Marche')).toHaveLength(5);
  expect(screen.getAllByTitle('Arrêt')).toHaveLength(5);
  expect(screen.getByRole('button', { name: 'Reset' })).toBeVisible();
});

test('synchronization labels distinguish delays and widths for the same instrument', () => {
  render(<Synchronization />);
  for (const name of ['NI6071E', 'Faraday', 'WCM']) {
    const delay = screen.getByLabelText(`Délais ${name}:`);
    const width = screen.getByLabelText(`Largeur ${name}:`);
    expect(delay).toHaveAttribute('placeholder', '0.0');
    expect(width).toHaveAttribute('placeholder', '0.0');
    expect(delay).not.toBe(width);
  }
});

test('the example supplies five distinct names to the PDU view', () => {
  render(<NetioExample />);
  expect(screen.getAllByRole('listitem').map(item => item.textContent)).toEqual([
    'elyse/pdu/netio1', 'elyse/pdu/netio2', 'elyse/pdu/netio3', 'elyse/pdu/netio4', 'elyse/pdu/netio5',
  ]);
});
