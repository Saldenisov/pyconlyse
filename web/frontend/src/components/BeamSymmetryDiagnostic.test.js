import React from 'react';
import { render, screen } from '@testing-library/react';
import BeamSymmetryDiagnostic, { decodeSymmetryMap } from './BeamSymmetryDiagnostic';

const diagnostics = { map_rows: 2, map_columns: 3, level_axis: [.2, .8], angle_deg: [0, 120, 240],
  map_base64: btoa(String.fromCharCode(0, 128, 255, 255, 128, 0)) };

test('decodes a bounded map and rejects inconsistent geometry and invalid base64', () => {
  expect(decodeSymmetryMap(diagnostics).bytes.length).toBe(6);
  expect(decodeSymmetryMap({ ...diagnostics, map_rows: 3 })).toBeNull();
  expect(decodeSymmetryMap({ ...diagnostics, map_base64: '%%%' })).toBeNull();
  expect(decodeSymmetryMap({ ...diagnostics, angle_deg: [null, 120, 240] })).toBeNull();
  expect(decodeSymmetryMap({ ...diagnostics, map_columns: 360 })).toBeNull();
});

test('shows real zero as a measurement, not a missing value, and clears invalid maps', () => {
  const original = HTMLCanvasElement.prototype.getContext;
  const putImageData = jest.fn();
  HTMLCanvasElement.prototype.getContext = jest.fn(() => ({
    createImageData: (w, h) => ({ data: new Uint8ClampedArray(w*h*4) }), putImageData,
  }));
  try {
    const view = render(<BeamSymmetryDiagnostic measurement={{ valid: true, symmetry_error_pct: 0,
      opposite_asymmetry_pct: 2.345, diagnostics }} />);
    expect(screen.getByText('0.00%')).toBeInTheDocument();
    expect(screen.getByText('2.35%')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Angular intensity deviation along fixed Gaussian ellipses' })).toBeInTheDocument();
    // High model levels must appear at the top; first pixel is from the last matrix row.
    expect(putImageData.mock.calls[0][0].data[0]).toBe(200);
    view.rerender(<BeamSymmetryDiagnostic measurement={{ valid: false, reason: 'Gaussian fit unavailable', symmetry_error_pct: 0 }} />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.getByText('Gaussian fit unavailable')).toBeInTheDocument();
  } finally { HTMLCanvasElement.prototype.getContext = original; }
});
