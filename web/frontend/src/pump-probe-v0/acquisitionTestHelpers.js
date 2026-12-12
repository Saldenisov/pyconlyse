import { fireEvent, screen, within } from '@testing-library/react';

export function v0ScanSettings() {
  const acquisition = screen.getByRole('tabpanel', { name: 'Acquisition' });
  return within(within(acquisition).getByRole('region', { name: 'Scan settings' }));
}

export function clickV0RunAction(name) {
  const tab = screen.getByRole('tab', { name: 'Acquisition' });
  if (tab.getAttribute('aria-selected') !== 'true') {
    fireEvent.click(tab);
  }
  const button = v0ScanSettings().getByRole('button', { name });
  expect(button).toBeEnabled();
  fireEvent.click(button);
}
