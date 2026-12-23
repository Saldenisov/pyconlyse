import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import Vd2Practice from '../Vd2Practice';
import TreatmentHelp from '../TreatmentHelp';

const button = name => screen.getByRole('button', { name });
const click = (...names) => names.forEach(name => fireEvent.click(button(name)));
const change = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const status = () => screen.getByRole('status');
let previousFetch;

beforeEach(() => {
  previousFetch = global.fetch;
  global.fetch = jest.fn(() => { throw new Error('The practice exercises must stay offline'); });
});
afterEach(() => {
  const mock = global.fetch;
  global.fetch = previousFetch;
  expect(mock).not.toHaveBeenCalled();
});

test('paired practice calculates frame count, rehearses the fault path and opens a simulated manifest', () => {
  render(<Vd2Practice />);
  change('Pairs', '0');
  expect(button('Do Measurement')).toBeDisabled();
  change('Pairs', '250');
  expect(screen.getByText('500 frames · 50 s at 10 Hz')).toBeVisible();
  fireEvent.click(screen.getByLabelText('First frame with electrons'));
  expect(screen.getByRole('group', {name:'Example recording order'})).toHaveTextContent(/^BASEABS/);
  click('Do Measurement', 'Record Bruit', 'Confirm position', 'Simulate missing Burst');
  expect(status()).toHaveTextContent('Burst is off');
  click('Return to setup', 'Do Measurement', 'Record Bruit', 'Confirm position', 'Check result');
  expect(status()).toHaveTextContent('250 pairs saved');
  click('Project Manifest');
  expect(status()).toHaveTextContent('Data Treatment · Water');
});

test('precision exercise distinguishes reaching the pair limit from meeting the target', () => {
  render(<Vd2Practice />);
  change('Stop condition', 'target');
  change('Maximum error (mOD)', '0');
  expect(button('Do Measurement')).toBeDisabled();
  change('Maximum error (mOD)', '2');
  fireEvent.click(screen.getByLabelText('Measure Bruit'));
  click('Do Measurement');
  expect(status()).toHaveTextContent('Compatible project Bruit');
  click('Confirm position', 'Check result');
  expect(status()).toHaveTextContent('precision is unconfirmed');
});

test('5 Hz steps keep the dark exposure and two separate phases', () => {
  render(<Vd2Practice />);
  change('Measurement rate', '5');
  expect(screen.queryByLabelText('Pairs')).toBeNull();
  click('Bruit', 'Record Bruit', 'Base', 'Absorption');
  expect(status()).toHaveTextContent('Bruit, Base and Absorption are ready');
});

test('treatment steps reset or apply a preview, validate the ABS interval and check a DAT receipt', () => {
  render(<TreatmentHelp />);
  click('Select Folder','Preview cleaning');
  expect(status()).toHaveTextContent('10 of 12 kept');
  click('Reset preview','Preview cleaning','Apply mask to H5','Draw ABS window');
  change('Last row', '21');
  expect(button('Calculate OD')).toBeDisabled();
  change('Last row', '17');
  click('Calculate OD');
  change('Save File Name', 'test');
  expect(button('Save Result')).toBeDisabled();
  change('Save File Name', 'test.dat');
  click('Save Result');
  expect(status()).toHaveTextContent('Water/test.dat');
  click('Reset demo');
  expect(button('Select Folder')).toBeEnabled();
});

test('manifest practice queues selected results and classic mode skips the spectral reference', () => {
  render(<TreatmentHelp />);
  change('Example source', 'manifest');
  click('Load manifest');
  change('Calculation mode', 'averaged');
  expect(screen.queryByRole('button', {name: 'Draw ABS window'})).toBeNull();
  click('Calculate new only');
  expect(status()).toHaveTextContent('Water completed');
  expect(screen.queryByRole('button', {name:'Save Result'})).toBeNull();
});

test('treatment headings and troubleshooting are reachable from the guide', () => {
  render(<TreatmentHelp />);
  expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(5);
  const title = screen.getByText('Calculate OD is disabled or the cleaning preview is stale');
  const content = screen.getByText(/Check the assigned inputs and the queue/);
  expect(content).not.toBeVisible();
  fireEvent.click(title);
  expect(content).toBeVisible();
});
