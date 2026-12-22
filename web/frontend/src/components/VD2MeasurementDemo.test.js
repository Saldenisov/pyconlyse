import { fireEvent, render, screen, within } from '@testing-library/react';
import VD2MeasurementDemo from './VD2MeasurementDemo';

test('right-click opens the video menu while normal left-click starts the measurement', () => {
  const start = jest.fn();
  render(<VD2MeasurementDemo onStart={start} />);
  const command = screen.getByRole('button', { name: 'Do Measurement' });
  fireEvent.contextMenu(command);
  fireEvent.click(screen.getByRole('menuitem', { name: 'Show step-by-step demo' }));
  const video = screen.getByRole('dialog', { name: 'VD2 measurement walkthrough' });
  expect(within(video).getByLabelText('VD2 measurement walkthrough video')).toHaveAttribute('src',
    expect.stringContaining('vd2-measurement-demo.webm'));
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(within(video).getByRole('button', { name: 'Close' }));
  expect(command).toHaveFocus();
  fireEvent.click(command);
  expect(start).toHaveBeenCalledTimes(1);
});

test('disabled measurements offer the same help from the mouse and keyboard', () => {
  const start = jest.fn();
  render(<VD2MeasurementDemo disabled onStart={start} />);
  const group = screen.getByRole('group', { name: 'Measurement controls' });
  expect(screen.getByRole('button', { name: 'Do Measurement' })).toBeDisabled();
  fireEvent.contextMenu(group);
  fireEvent.keyDown(screen.getByRole('menuitem'), { key: 'Escape' });
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  expect(group).toHaveFocus();
  fireEvent.keyDown(group, { key: 'F10', shiftKey: true });
  fireEvent.click(screen.getByRole('menuitem'));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByRole('button', { name: /Read preparation errors/ })).toBeVisible();
  expect(dialog.getByRole('button', { name: /Flash Lamp in Hardware setup/ })).toBeVisible();
  expect(dialog.getByRole('button', { name: /Flash Lamp beside Acquisition Live/ })).toBeVisible();
  expect(dialog.getByRole('button', { name: /Cherenkov and spectral reference/ })).toBeVisible();
  const player = dialog.getByLabelText('VD2 measurement walkthrough video');
  fireEvent.click(dialog.getByRole('button', { name: '0:48 Start Live from Acquisition' }));
  expect(player.currentTime).toBe(48);
  fireEvent.click(dialog.getByRole('button', { name: '1:29 Verify Burst during 10 Hz Bruit' }));
  expect(player.currentTime).toBe(89);
  fireEvent.click(dialog.getByRole('button', { name: '1:42 Verify Burst during 10 Hz ABS/BASE' }));
  expect(player.currentTime).toBe(102);
  fireEvent.click(dialog.getByRole('button', { name: '2:10 Continuous-lamp Bruit' }));
  expect(player.currentTime).toBe(130);
  expect(start).not.toHaveBeenCalled();
});
