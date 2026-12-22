import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import TreatmentPreviewPlots from './TreatmentPreviewPlots';
import { CleaningKineticsPreview } from './TabsControl.roleSelectionStatus';
import { previewCurve } from './treatmentPreviewCurves';

jest.mock('plotly.js-dist', () => ({ react: jest.fn(), purge: jest.fn() }));

const originalObserver = global.ResizeObserver;
beforeEach(() => {
  global.ResizeObserver = class { observe() {} disconnect() {} };
  Plotly.react.mockClear().mockResolvedValue(undefined);
});
afterEach(() => { global.ResizeObserver = originalObserver; });

const curve = previewCurve({
  fluorescence: true, active_data_type: 'DAT', file_info: { file_path: 'sample_fluorescence.dat' },
  cursors: { x1: 0, x2: 2, y1: 0, y2: 4, x1_value: 400, x2_value: 600, y1_value: -1, y2_value: 10 },
  kinetics: { x: [-1, 0, 1, 10], y: [3, 10, -1, 0], time_scale: 'µs' },
  spectrum: { x: [400, 600], y: [5, 6] },
});
const chart = node => Plotly.react.mock.calls.findLast(([element]) => element === node);

test('Log scales both signal axes, keeps all delays and stays synchronized across kinetics plots', () => {
  const saved = { ...curve, unit:'OD', seriesIds: {kinetics:'other'}, kinetics:{ x:[0, 1000, 2000], y:[0, 1, 2], time_scale:'ns' } };
  const {container} = render(<TreatmentPreviewPlots active={curve} comparisons={{kinetics:[saved], spectrum:[]}} />);
  const main = container.querySelector('.kinetics-plot');
  const toggle = screen.getByRole('button', {name:'Log'});
  expect(chart(main)[2].xaxis.type).toBe('linear');
  expect(chart(main)[2].yaxis.type).toBe('linear');
  expect(chart(main)[2].yaxis.title).toBe('counts');
  expect(chart(main)[2]).toMatchObject({dragmode:'pan', xaxis:{showgrid:true, nticks:7}, yaxis:{showgrid:true}});
  expect(chart(main)[3].scrollZoom).toBe(true);
  expect(chart(container.querySelector('.spectrum-plot'))[2].xaxis).toMatchObject({showgrid:true, nticks:7});
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-pressed','true');
  expect(toggle).toHaveTextContent('Y > 0');
  expect(chart(main)[2].xaxis.type).toBe('linear');
  expect(chart(main)[2].yaxis.type).toBe('log');
  expect(chart(main)[2].yaxis2.type).toBe('log');
  expect(chart(main)[1][0].x).toEqual([-1, 0, 1, 10]);
  expect(chart(main)[1][0].y).toEqual([3, 10, null, null]);
  expect(chart(main)[1][1].x).toEqual([0, 1, 2]);
  expect(chart(main)[1][1].y).toEqual([null, 1, 2]);
  expect(curve.kinetics.y).toEqual([3, 10, -1, 0]);
  expect(chart(container.querySelector('.spectrum-plot'))[2].xaxis.type).toBe('linear');
  expect(chart(container.querySelector('.spectrum-plot'))[2].yaxis.type).toBe('linear');
  fireEvent.click(screen.getByRole('button',{name:'Open Kinetics'}));
  const popup = screen.getByRole('dialog',{name:'Kinetics'});
  expect(chart(popup.querySelector('.kinetics-plot'))[2].xaxis.type).toBe('linear');
  expect(chart(popup.querySelector('.kinetics-plot'))[2].yaxis.type).toBe('log');
  fireEvent.click(within(popup).getByRole('button',{name:'Log'}));
  expect(chart(main)[2].xaxis.type).toBe('linear');
  expect(chart(main)[1][0].x).toEqual([-1, 0, 1, 10]);
  expect(chart(main)[2].yaxis.type).toBe('linear');
  expect(chart(main)[1][0].y).toEqual([3, 10, -1, 0]);
});

test('Cleaning masks nonpositive signals independently, including isolated positive points', () => {
  const view = { x: [-1, 0, 1], average: [0, 2, -2], traces: [{y:[1, -2, 3]}] };
  const {container, rerender} = render(<CleaningKineticsPreview view={view} />);
  const plot = container.querySelector('.cleaning-preview-plot');
  const toggle = screen.getByRole('button',{name:'Log'});
  fireEvent.click(toggle);
  expect(chart(plot)[2].xaxis.type).toBe('linear');
  expect(chart(plot)[2].yaxis.type).toBe('log');
  expect(chart(plot)[1][1].x).toEqual([-1, 0, 1]);
  expect(chart(plot)[1][0].y).toEqual([1, null, 3]);
  expect(chart(plot)[1][1].y).toEqual([null, 2, null]);
  expect(chart(plot)[1][1].mode).toBe('lines+markers');
  rerender(<CleaningKineticsPreview view={{...view, average:[-2, -1, 0], traces:[]}} />);
  expect(toggle).toBeDisabled();
  expect(chart(plot)[2].yaxis.type).toBe('linear');
  expect(chart(plot)[1][0].y).toEqual([-2, -1, 0]);
});

test('Cleaning can switch back to linear even if the server recommended log', () => {
  const view = {x:[-5,0], average:[4,9], y_axis_type:'log'};
  const {container} = render(<CleaningKineticsPreview view={view} />);
  const toggle = screen.getByRole('button',{name:'Log'});
  const plot = container.querySelector('.cleaning-preview-plot');
  expect(toggle).toHaveAttribute('aria-pressed','true');
  expect(chart(plot)[2].yaxis.type).toBe('log');
  fireEvent.click(toggle);
  expect(chart(plot)[2].yaxis.type).toBe('linear');
  expect(chart(plot)[1][0].x).toEqual([-5,0]);
});
