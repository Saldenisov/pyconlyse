import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import AlignmentRadar from './AlignmentRadar';
import { PlotlyChart } from './components.PlotPanel';

jest.mock('./components.PlotPanel', () => ({ PlotlyChart: jest.fn(() => null) }));

test('compares ten relative axes and displays native settings for each trial', () => {
  const itest = { 'T1-1': 3.97, 'T1-2': 4, H1: 0.1, V1: 0.2, Dip1: 1.5, Bcd1: 1 };
  const supervision = { 'Phase HF / Laser': 160, Focus: 50, 'HD (H2)': -0.5, 'VD (V2)': -0.1 };
  const origin = { ...itest, ...supervision, 'T1-1': 3.92, 'Phase HF / Laser': 162.5 };
  const comparisons = [
    { channel: 'T1-1', current_a: 4.02, score_mod: 10 },
    { channel: 'Dip1', current_a: 1.55, score_mod: 12, point: { ...origin, Dip1: 1.55 } },
  ];
  render(<AlignmentRadar itest={itest} supervision={supervision} settings={{ job: { origin, comparisons } }} />);
  const traces = () => PlotlyChart.mock.calls.at(-1)[0].data;
  expect(new Set(traces()[0].theta).size).toBe(10);
  expect(traces()[0].theta).toEqual(expect.arrayContaining(['H2', 'V2']));
  expect(traces()[1].r[0]).toBeCloseTo(1.5);
  expect(traces()[1].r[6]).toBeCloseTo(0.5);
  expect(traces()[2].r[4]).toBeCloseTo(1.5);
  expect(screen.getByText('1.550 A')).toBeInTheDocument();
  expect(screen.getByText('160.0 °')).toBeInTheDocument();

  fireEvent.change(screen.getByRole('combobox', { name: 'Trial' }), { target: { value: '0' } });
  expect(traces()[2].r[0]).toBeCloseTo(2);
  expect(traces()[2].r[4]).toBeNull();
  expect(within(screen.getByRole('row', { name: /T1-1/ })).getByText('4.020 A')).toBeInTheDocument();
});
