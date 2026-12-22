import { fireEvent, render, screen } from '@testing-library/react';
import AlignmentSampleStage from './AlignmentSampleStage';

test('assigns a local coordinate without moving and converts targets back to bounded hardware coordinates', () => {
  const onMove = jest.fn();
  const props = { originKey: 'test-stage', positionMm: 12.5, targetMm: 12.5, available: true, onMove };
  window.localStorage.clear();
  const view = render(<AlignmentSampleStage {...props} />);

  fireEvent.click(screen.getByRole('button', { name: 'Assign' }));
  expect(screen.getByText('0,00 mm')).toBeInTheDocument();
  expect(onMove).not.toHaveBeenCalled();

  view.unmount();
  render(<AlignmentSampleStage {...props} />);
  const target = screen.getByRole('spinbutton', { name: 'Target (mm)' });
  fireEvent.change(target, { target: { value: '-13' } });
  expect(screen.getByRole('button', { name: 'Move' })).toBeDisabled();
  fireEvent.change(target, { target: { value: '-2.5' } });
  fireEvent.click(screen.getByRole('button', { name: 'Move' }));
  expect(onMove).toHaveBeenCalledWith(10);
  window.localStorage.clear();
});
