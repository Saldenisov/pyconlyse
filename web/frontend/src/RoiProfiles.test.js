import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { RoiProfiles, updateRoisFromBounds } from './PumpProbeVD2';

const preview = { width: 4, height: 4, pixels_b64: btoa(String.fromCharCode(...Array.from({ length: 16 }, (_, i) => i))) };
const rois = [{ id: 'a', type: 'vertical', x0: 0, x1: 0, y0: 0, y1: 3 },
  { id: 'b', type: 'vertical', x0: 2, x1: 3, y0: 0, y1: 3 }];

function expectLinearAxis(rendered, values) {
  const start = Math.min(...rendered);
  const span = Math.max(...rendered) - start;
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  expect(span).toBeGreaterThan(0);

  values.forEach((value, index) => {
    const fraction = (value - minimum) / (maximum - minimum);
    const expected = start + fraction * span;
    // Both endpoints and intermediate coordinates are rounded to 0.1 SVG unit.
    expect(Math.abs(rendered[index] - expected)).toBeLessThan(0.11);
  });
}

function expectSharedCoordinates(series) {
  const points = series.flatMap(([curve, expected]) => {
    const coordinates = curve.getAttribute('d')?.match(/[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?/gi) ?? [];
    expect(coordinates).toHaveLength(2 * expected.length);
    return expected.map(([pixel, intensity], index) => ({
      pixel,
      intensity,
      x: Number(coordinates[2 * index]),
      y: Number(coordinates[2 * index + 1]),
    }));
  });
  expectLinearAxis(points.map(point => point.x), points.map(point => point.pixel));
  // SVG y increases downward as intensity decreases.
  expectLinearAxis(points.map(point => point.y), points.map(point => -point.intensity));
}

test('all same-type ROI curves share axes and retain different intensities; legend selects the editable ROI', () => {
  const select = jest.fn();
  const props = { preview, rois, onSelect: select };
  const view = render(<RoiProfiles {...props} selectedId="a" />);
  const graph = screen.getByRole('img', { name: 'Kinetics dynamic profile' });
  const firstCurve = within(graph).getByRole('button', { name: 'ROI 1 kinetics', pressed: true });
  const secondCurve = within(graph).getByRole('button', { name: 'ROI 2 kinetics', pressed: false });

  // Both ROIs cover rows 0–3. Their mean intensities differ by 2.5 on every row.
  expect(graph).toHaveTextContent('camera Y, px');
  expect(within(graph).getByText('0')).toBeInTheDocument();
  expect(within(graph).getByText('3')).toBeInTheDocument();
  expectSharedCoordinates([
    [firstCurve, [[0, 0], [1, 4], [2, 8], [3, 12]]],
    [secondCurve, [[0, 2.5], [1, 6.5], [2, 10.5], [3, 14.5]]],
  ]);
  expect(firstCurve.getAttribute('stroke')).not.toBe(secondCurve.getAttribute('stroke'));

  const legend = within(screen.getByLabelText('Kinetics regions'));
  const firstLegend = legend.getByRole('button', { name: 'ROI 1', pressed: true });
  const secondLegend = legend.getByRole('button', { name: 'ROI 2', pressed: false });
  fireEvent.click(secondLegend);
  expect(select.mock.calls).toEqual([['b']]);

  view.rerender(<RoiProfiles {...props} selectedId="b" />);
  expect(firstLegend).toHaveAttribute('aria-pressed', 'false');
  expect(secondLegend).toHaveAttribute('aria-pressed', 'true');
  expect(firstCurve).toHaveAttribute('aria-pressed', 'false');
  expect(secondCurve).toHaveAttribute('aria-pressed', 'true');
  fireEvent.keyDown(firstCurve, { key: 'Enter' });
  fireEvent.keyDown(secondCurve, { key: ' ' });
  expect(select.mock.calls).toEqual([['b'], ['a'], ['b']]);

  const height = screen.getByRole('slider', { name: 'ROI plot height' });
  expect(height).toHaveValue('1');
  fireEvent.change(height, { target: { value: '1.5' } });
  expect(height).toHaveValue('1.5');
  view.rerender(<RoiProfiles {...props} rois={[rois[0]]} selectedId="a" />);
  expect(within(graph).queryByLabelText('ROI 2 kinetics')).not.toBeInTheDocument();
  expect(legend.queryByRole('button', { name: 'ROI 2' })).not.toBeInTheDocument();
});

test('mixed regions overlay on the matching spectrum/kinetics plot with actual pixel coordinates', () => {
  const mixedRois = [
    { id: 'a', type: 'rectangle', x0: 1, x1: 2, y0: 1, y1: 3 },
    { id: 'b', type: 'horizontal', x0: 0, x1: 3, y0: 1, y1: 1 },
  ];
  render(<RoiProfiles preview={preview} rois={mixedRois} selectedId="a" />);

  const spectrum = within(screen.getByRole('img', { name: 'Spectrum dynamic profile' }));
  expect(spectrum.getByText('camera X, px')).toBeInTheDocument();
  expect(spectrum.getByText('0')).toBeInTheDocument();
  expect(spectrum.getByText('3')).toBeInTheDocument();
  // The rectangle occupies columns 1–2 on the same axis as the full-width horizontal ROI.
  const rectangleSpectrum = spectrum.getByLabelText('ROI 1 spectrum', { selector: 'path' });
  const horizontalSpectrum = spectrum.getByLabelText('ROI 2 spectrum', { selector: 'path' });
  expectSharedCoordinates([
    [rectangleSpectrum, [[1, 9], [2, 10]]],
    [horizontalSpectrum, [[0, 4], [1, 5], [2, 6], [3, 7]]],
  ]);
  expect(spectrum.queryByRole('button')).not.toBeInTheDocument();

  const kinetics = within(screen.getByRole('img', { name: 'Kinetics dynamic profile' }));
  expect(kinetics.getByText('camera Y, px')).toBeInTheDocument();
  expect(kinetics.getByText('1')).toBeInTheDocument();
  expect(kinetics.getByText('3')).toBeInTheDocument();
  const rectangleKinetics = kinetics.getByLabelText('ROI 1 kinetics', { selector: 'path' });
  expectSharedCoordinates([[rectangleKinetics, [[1, 5.5], [2, 9.5], [3, 13.5]]]]);
  expect(kinetics.queryByLabelText('ROI 2 kinetics')).not.toBeInTheDocument();
  expect(kinetics.queryByRole('button')).not.toBeInTheDocument();
});

test('linked edits move/resize regions together, clamp edges and preserve independent edits', () => {
  const next = { x0: 1, x1: 1, y0: 0, y1: 3 };
  expect(updateRoisFromBounds(rois, 'a', next, false, 4, 4)[1]).toBe(rois[1]);
  expect(updateRoisFromBounds(rois, 'a', next, true, 4, 4)).toEqual(rois);
  expect(updateRoisFromBounds(rois, 'a', next, true, 6, 4)[1]).toMatchObject({ x0: 3, x1: 4, y0: 0, y1: 3 });
  expect(updateRoisFromBounds(rois, 'a', { ...next, x0: 0 }, true, 6, 4)[1]).toMatchObject({ x0: 2, x1: 4 });
  expect(rois[0].x0).toBe(0);
});
