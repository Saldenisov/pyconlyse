import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import NeutralDensityFilter, { NeutralDensityPage } from './NeutralDensityFilter';

const realFetch = global.fetch;
const response = data => ({ ok: true, json: async () => ({ success: true, ...data }) });
const value = JSON.stringify({ ready: true, position_mm: .17, counts: 1270088, min_mm: 0, max_mm: 6 });
afterEach(() => { global.fetch = realFetch; });

test.each([['jplarbre', true], ['admin', false]])('standalone filter uses the account theme for %s', async (username, light) => {
  global.fetch = jest.fn(async url => response(url === '/api/status' ? { authenticated: true, username } : { value }));
  render(<NeutralDensityPage />);
  await screen.findByText('0.1700 mm');
  expect(screen.getByRole('main').classList.contains('is-light')).toBe(light);
});

test('alignment keeps the shared position, step and stop in the small panel', async () => {
  global.fetch = jest.fn().mockResolvedValue(response({ value }));
  render(<NeutralDensityFilter compact />);
  await screen.findByText('0.1700 mm');
  expect(screen.getByText('Move')).toBeDisabled();
  expect(screen.getByRole('link', { name: 'Neutral Density Filter' })).toHaveAttribute('href', '/neutral-density-filter');
  expect(screen.queryByRole('combobox')).toBeNull();
  fireEvent.contextMenu(screen.getByLabelText('Target (mm)'));
  expect(screen.getByRole('menuitemradio',{name:'0.01 mm'})).toHaveAttribute('aria-checked','true');
  fireEvent.keyDown(document,{key:'Escape'});
  expect(screen.getByLabelText('Decrease ND position')).toBeEnabled();
  expect(screen.getByText('Stop')).toBeEnabled();
});

test('compact absolute target in mm uses checked position on Enter without moving on edit', async () => {
  global.fetch = jest.fn().mockResolvedValue(response({ value }));
  render(<NeutralDensityFilter compact />);
  await screen.findByText('0.1700 mm');
  const field = screen.getByLabelText('Target (mm)');
  fireEvent.keyDown(field, {key:'Enter'});
  fireEvent.change(field, {target:{value:'7'}});
  fireEvent.keyDown(field, {key:'Enter'});
  expect(screen.getByText('Move')).toBeDisabled();
  fireEvent.change(field, {target:{value:'5'}});
  expect(global.fetch).toHaveBeenCalledTimes(1);
  fireEvent.keyDown(field, {key:'Enter'});
  await waitFor(() => expect(global.fetch.mock.calls[1][0]).toMatch(/ND_FILTER\/command\/MoveChecked$/));
  expect(JSON.parse(global.fetch.mock.calls[1][1].body)).toEqual({args:[1270088,5]});
  await screen.findByText('0.1700 mm');
});

test('step commands are absolute, guarded by raw position, and never sent on mount', async () => {
  global.fetch = jest.fn().mockResolvedValue(response({ value }));
  render(<NeutralDensityFilter />);
  await screen.findByText('0.1700 mm');
  expect(global.fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByLabelText('Decrease ND position'));
  await waitFor(() => expect(global.fetch.mock.calls[1][0]).toMatch(/ND_FILTER\/command\/MoveChecked$/));
  expect(JSON.parse(global.fetch.mock.calls[1][1].body)).toEqual({ args: [1270088, .16] });
  await screen.findByText('0.1700 mm');
});

test('rejects invalid targets and preserves stop during acquisition', async () => {
  global.fetch = jest.fn().mockResolvedValue(response({ value }));
  const { rerender } = render(<NeutralDensityFilter />);
  await screen.findByText('0.1700 mm');
  fireEvent.change(screen.getByLabelText('Target (mm)'), { target: { value: '6.5' } });
  expect(screen.getByText('Move')).toBeDisabled();
  rerender(<NeutralDensityFilter readOnly />);
  expect(screen.getByLabelText('Increase ND position')).toBeDisabled();
  expect(screen.getByText('Stop')).toBeEnabled();
});


test.each([[0, /Previous travel fault.*within 0–6 mm/],[-0.001, /Counter -0.001 mm outside 0–6 mm/],
  [6,/Previous travel fault/],[6.01,/Counter 6.01 mm outside/]])('explains ND range fault at %s without clearing it',async(position_mm,message)=>{
  const status={...JSON.parse(value),position_mm,ready:false,error:'Position outside configured travel.'};
  global.fetch=jest.fn().mockResolvedValue(response({value:JSON.stringify(status)}));
  render(<NeutralDensityFilter compact/>);
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(screen.getByLabelText('Increase ND position')).toBeDisabled();
  expect(screen.getByText('Reconnect')).toBeEnabled();
  expect(global.fetch).toHaveBeenCalledTimes(1);
});
