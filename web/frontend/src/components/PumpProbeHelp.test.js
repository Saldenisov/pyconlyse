import { act, fireEvent, render, screen } from '@testing-library/react';
import PumpProbeHelp from './PumpProbeHelp';
import QualityFilterControls from '../pump-probe-v0/QualityFilterControls';

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

test('a disabled V0 field explains the lock and updates without a click or a second hover', async () => {
  const change = jest.fn();
  const view = available => <PumpProbeHelp>
    <QualityFilterControls available={available} disabled={!available}
      settings={{enabled: true, maxMod: '5'}} onChange={change} />
  </PumpProbeHelp>;
  const { rerender } = render(view(false));
  const field = screen.getByRole('spinbutton', { name: 'Max predicted SD (mOD)' });
  expect(field).toBeDisabled();
  fireEvent.pointerOver(field);
  act(() => jest.advanceTimersByTime(900));
  expect(screen.getByRole('tooltip')).toHaveTextContent('updated Web backend');
  await act(async () => rerender(view(true)));
  expect(screen.getByRole('tooltip')).toHaveTextContent('Lower limits reject more pulses');
  expect(change).not.toHaveBeenCalled();
});

test('one site hint covers a disabled button inside a nested instrument page', () => {
  const action = jest.fn();
  render(<PumpProbeHelp as="div"><PumpProbeHelp>
    <button disabled data-help="Wait for saving." onClick={action}>Start</button>
  </PumpProbeHelp></PumpProbeHelp>);
  const button = screen.getByRole('button');
  fireEvent.pointerOver(button);
  act(() => jest.advanceTimersByTime(900));
  expect(screen.getByRole('tooltip')).toHaveTextContent('Wait for saving.');
  expect(action).not.toHaveBeenCalled();
  fireEvent.scroll(window);
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('a pending hint can be cancelled before it appears', () => {
  render(<PumpProbeHelp><button data-help="Inspect a file.">Open</button></PumpProbeHelp>);
  fireEvent.pointerOver(screen.getByRole('button'));
  fireEvent.keyDown(document, { key: 'Escape' });
  act(() => jest.advanceTimersByTime(900));
  expect(screen.queryByRole('tooltip')).toBeNull();
});

test('a removed button leaves no hint and unrelated descriptions survive', async () => {
  const { rerender } = render(<PumpProbeHelp>
    <button aria-describedby="reason" data-help="Inspect a file.">Open</button>
  </PumpProbeHelp>);
  const button = screen.getByRole('button');
  fireEvent.focus(button);
  act(() => jest.advanceTimersByTime(900));
  expect(button.getAttribute('aria-describedby').split(' ')).toContain(screen.getByRole('tooltip').id);
  await act(async () => rerender(<PumpProbeHelp><p>Another page</p></PumpProbeHelp>));
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(button).toHaveAttribute('aria-describedby', 'reason');
});

test('shows hovering help after a deliberate pause and cancels it on exit', () => {
  render(<PumpProbeHelp><button data-help="Inspect the detector signal.">Live</button></PumpProbeHelp>);
  const control = screen.getByRole('button', { name: 'Live' });
  fireEvent.pointerOver(control);
  act(() => jest.advanceTimersByTime(600));
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  act(() => jest.advanceTimersByTime(300));
  expect(screen.getByRole('tooltip')).toHaveTextContent('Inspect the detector signal.');
  fireEvent.pointerOut(control);
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
});

test('keyboard focus links the tooltip to its input and Escape clears the description', () => {
  render(<PumpProbeHelp><label data-help="Name the recording.">Sample name<input /></label></PumpProbeHelp>);
  const control = screen.getByRole('textbox', { name: 'Sample name' });
  fireEvent.focus(control);
  act(() => jest.advanceTimersByTime(900));
  expect(control).toHaveAccessibleDescription('Name the recording.');
  fireEvent.keyDown(control, { key: 'Escape' });
  expect(control).not.toHaveAttribute('aria-describedby');
});
