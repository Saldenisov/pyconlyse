import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import Equipment from './Equipment';

function CurrentRoute() {
  const { pathname } = useLocation();
  return <output aria-label="Current route">{pathname}</output>;
}

function renderEquipment() {
  render(
    <MemoryRouter initialEntries={['/equipment']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Equipment />
      <CurrentRoute />
    </MemoryRouter>
  );
}

function selectEquipment(name) {
  fireEvent.click(screen.getByRole('img', { name }));
}

test.each([
  ['PDU', 'PDU - NETIO Clients', 'Open PDU Clients', '/pdu-clients'],
  ['Motorized Stages', 'Motorized Stages', 'Standa Motors Control', '/standa-motors'],
  ['Motorized Stages', 'Motorized Stages', 'Zaber mirror stage', '/zaber-stage'],
  ['Cameras', 'Cameras - Camera Controllers', 'Open Basler Cameras', '/cameras-clients'],
  ['Cameras', 'Cameras - Camera Controllers', 'Open Spectroscopy', '/spectroscopy-clients'],
  ['Magnets', 'Magnets - Itest', 'Open Magnets Clients', '/magnets-clients'],
  ['DAQmx', 'DAQmx Control', 'Open TRANCON DAQ Controls', '/daqmx-clients'],
  ['Vacuum', 'Vacuum Monitoring', 'Open Vacuum Clients', '/vacuum-clients'],
  ['Laser Pointing', 'Laser Pointing', 'Open Laser Pointing Controllers', '/laser-pointing-clients'],
  ['Electronics', 'Electronics', 'Open Electronics Controllers', '/electronics-clients'],
  ['Electronics', 'Electronics', 'TOPAS', '/topas'],
])('%s modal %s routes through %s to %s', (equipment, title, action, route) => {
  renderEquipment();
  selectEquipment(equipment);
  expect(screen.getByRole('heading', { name: title, level: 2 })).toBeVisible();
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/equipment');

  fireEvent.click(screen.getByRole('button', { name: action }));

  expect(screen.getByLabelText('Current route')).toHaveTextContent(route);
  expect(screen.queryByRole('heading', { name: title, level: 2 })).not.toBeInTheDocument();
});

test.each([
  ['PDU', 'PDU - NETIO Clients'],
  ['Motorized Stages', 'Motorized Stages'],
  ['Cameras', 'Cameras - Camera Controllers'],
  ['Magnets', 'Magnets - Itest'],
  ['DAQmx', 'DAQmx Control'],
  ['Vacuum', 'Vacuum Monitoring'],
  ['Laser Pointing', 'Laser Pointing'],
  ['Electronics', 'Electronics'],
])('%s dismisses through Close and its backdrop while clicks inside stay open', (equipment, title) => {
  renderEquipment();
  selectEquipment(equipment);
  const heading = screen.getByRole('heading', { name: title, level: 2 });
  fireEvent.click(heading);
  expect(heading).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(heading).not.toBeInTheDocument();

  selectEquipment(equipment);
  fireEvent.click(screen.getByText('', { selector: '.modal-overlay' }));
  expect(screen.queryByRole('heading', { name: title, level: 2 })).not.toBeInTheDocument();
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/equipment');
});

test('opens the OWIS backend URL in an isolated tab and closes the stage selector', () => {
  const open = jest.spyOn(window, 'open').mockReturnValue(null);
  try {
    renderEquipment();
    selectEquipment('Motorized Stages');
    fireEvent.click(screen.getByRole('button', { name: 'OWIS PS90 Control' }));

    const { protocol, hostname } = window.location;
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith(`${protocol}//${hostname}:5000/owis_ps90.html`, '_blank', 'noopener,noreferrer');
    expect(screen.queryByRole('heading', { name: 'Motorized Stages', level: 2 })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('/equipment');
  } finally {
    open.mockRestore();
  }
});

test('unwired Pumps reports its status and only the most recent card stays selected', () => {
  renderEquipment();
  selectEquipment('Vacuum');
  expect(screen.getByText('Open the Vacuum real-time monitor in a dedicated tab.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  selectEquipment('Pumps');

  expect(screen.getByText('Pumps page is not wired yet.')).toBeVisible();
  const selected = screen.getByText('', { selector: '.equipment-card.selected' });
  expect(within(selected).getByRole('heading', { name: 'Pumps' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/equipment');
});
