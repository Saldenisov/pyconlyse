import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ExperimentHelp from '../ExperimentHelp';

function openGuide() {
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <ExperimentHelp offline />
  </MemoryRouter>);
}

test('offline guide offers practice links without live experiment links', () => {
  openGuide();
  const contents = within(screen.getByRole('navigation', { name: 'Help topics' }));
  expect(contents.getByRole('link', { name: 'Practice analysis' })).toHaveAttribute('href', '#treatment-lab');
  expect(contents.getByRole('link', { name: 'Practice recording' })).toHaveAttribute('href', '#vd2-practice');
  expect(screen.queryByRole('link', { name: /prepare or unprepare/i })).not.toBeInTheDocument();
  expect(screen.getByText('Pyconlyse Web help')).toBeVisible();
});

test('the failed check example stays inside the offline guide', () => {
  openGuide();
  fireEvent.click(screen.getByRole('button', { name: 'Check failed' }));
  const example = screen.getByRole('region', {name:'VD2 operation stages'});
  fireEvent.click(within(example).getByText('1 failed checks'));
  expect(within(example).getByRole('link')).toHaveAttribute('href', '#vd2-shutter');
  expect(example.querySelector('a[target="_blank"]')).toBeNull();
});

test.each([
  ['Too many login attempts', 'Getting started'],
  ['Do Measurement is disabled', 'Pump-Probe VD2'],
  ['cleaning preview is stale', 'Data Treatment'],
  ['No matching project Bruit', 'Pump-Probe VD2'],
  ['Choose a photodiode mode', 'Pump-Probe VD2'],
  ['Missing ACK', 'ELYSE'],
  ['Check a fluorescence DAT', 'Data Treatment'],
  ['Inspect a saved recording', 'Pump-Probe V0'],
  ['A previous operation failed', 'Prepare Experiment'],
])('search opens the relevant recovery steps for %s', (query, topic) => {
  openGuide();
  const search = within(screen.getByRole('search'));
  fireEvent.change(search.getByRole('searchbox'), { target: { value: query } });
  fireEvent.click(search.getAllByRole('button')[0]);
  const chapter = within(screen.getByRole('region', { name: topic }));
  const step = chapter.getByText(new RegExp(query, 'i'), { selector: 'summary' });
  expect(step).toHaveFocus();
  expect(step).toBeVisible();
});

test('short error codes do not match substrings and French accents are optional', () => {
  openGuide();
  const search = within(screen.getByRole('search'));
  fireEvent.change(search.getByRole('searchbox'), {target:{value:'ACK'}});
  expect(search.getAllByRole('button')[0]).toHaveTextContent('Missing ACK');
  expect(search.queryByText(/wrong sign, gaps/)).toBeNull();
  fireEvent.change(search.getByRole('searchbox'), {target:{value:'telemetrie'}});
  expect(search.getAllByRole('button')[0]).toHaveTextContent('Telemetry is stale');
});

test('videos are opt-in, can seek to chapters and provide a fallback', () => {
  openGuide();
  const library = within(screen.getByRole('region', { name: 'Video and practice library' }));
  expect(library.queryByLabelText(/ video$/)).toBeNull();
  for (const trigger of library.getAllByRole('button', { name: /^Watch / })) {
    fireEvent.click(trigger);
    const video = library.getByLabelText(/ video$/);
    expect(video).toHaveAttribute('controls');
    const steps = within(library.getByRole('navigation')).getAllByRole('button');
    fireEvent.click(steps[1]);
    expect(video.currentTime).toBeGreaterThan(0);
    fireEvent.error(video);
    expect(library.getByRole('alert')).toHaveTextContent('Follow the illustrated steps');
    fireEvent.click(library.getByRole('button', { name: 'Close video' }));
    expect(trigger).toHaveFocus();
    expect(library.queryByLabelText(/ video$/)).toBeNull();
  }
});
