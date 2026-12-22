import { act, fireEvent, render, screen } from '@testing-library/react';
import PumpProbeHelp from './PumpProbeHelp';

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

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
