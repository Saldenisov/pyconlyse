import React, { StrictMode } from 'react';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import BeamOverlaySettings, {
  DEFAULT_BEAM_OVERLAY_SETTINGS, gaussianDisplayEllipses, useBeamOverlaySettings,
} from './BeamOverlaySettings';

const storageKey = (camera) => `pyconlyse.beam-overlay:${encodeURIComponent(camera)}`;

beforeEach(() => window.localStorage.clear());
afterEach(() => jest.restoreAllMocks());

const fit = {
  valid: true, centre: [103.2, 76.8], sigma_major_px: 20, sigma_minor_px: 11,
  major_axis_angle_deg: 37,
};

test('Gaussian contours preserve centre, covariance, rotation and linear intensity levels', () => {
  const contours = gaussianDisplayEllipses(fit, 5);
  expect(contours).toHaveLength(5);
  contours.forEach((contour, index) => {
    const level = 0.2 + 0.6 * index / 4;
    expect(contour.relative_height).toBeCloseTo(level, 14);
    expect(contour.centre).toEqual(fit.centre);
    expect(contour.centre).not.toBe(fit.centre);
    expect(contour.major_axis_angle_deg).toBe(37);
    expect(contour.semi_major_px / contour.semi_minor_px).toBeCloseTo(20 / 11, 14);
    expect(Math.exp(-0.5 * (contour.semi_major_px / 20) ** 2)).toBeCloseTo(level, 14);
    expect(contour.radius_px ** 2).toBeCloseTo(contour.semi_major_px * contour.semi_minor_px, 10);
  });
  expect(gaussianDisplayEllipses(fit, 1)[0].relative_height).toBe(0.5);
  expect(gaussianDisplayEllipses(fit, 0)).toHaveLength(1);
  expect(gaussianDisplayEllipses(fit, 99)).toHaveLength(9);
  expect(gaussianDisplayEllipses(fit, NaN)).toHaveLength(3);
});

test.each([
  null, { ...fit, valid: false }, { ...fit, centre: [NaN, 3] },
  { ...fit, sigma_minor_px: 0 }, { ...fit, sigma_major_px: 5 },
  { ...fit, major_axis_angle_deg: undefined }, { ...fit, sigma_major_px: '20' },
])('unreliable or malformed Gaussian fits produce no displayed ellipses: %p', (value) => {
  expect(gaussianDisplayEllipses(value, 3)).toEqual([]);
});

test('defaults are restored without initial storage writes', () => {
  const write = jest.spyOn(Storage.prototype, 'setItem');
  const hook = renderHook(() => useBeamOverlaySettings('Camera A'));
  expect(hook.result.current[0]).toEqual(DEFAULT_BEAM_OVERLAY_SETTINGS);
  expect(write).not.toHaveBeenCalled();
});

test('display preferences persist per camera and restore on remount', () => {
  const hook = renderHook(() => useBeamOverlaySettings('Camera A'));
  act(() => hook.result.current[1]({ axes: false, count: 7, opacity: 0.4 }));
  expect(JSON.parse(localStorage.getItem(storageKey('Camera A')))).toEqual({
    ...DEFAULT_BEAM_OVERLAY_SETTINGS, axes: false, count: 7, opacity: 0.4,
  });
  hook.unmount();
  const restored = renderHook(() => useBeamOverlaySettings('Camera A'));
  expect(restored.result.current[0].axes).toBe(false);
  expect(restored.result.current[0].count).toBe(7);
  expect(restored.result.current[0].opacity).toBe(0.4);
});

test('camera changes hydrate correct preferences without writing previous camera values', () => {
  const savedB = { ...DEFAULT_BEAM_OVERLAY_SETTINGS, enabled: false, opacity: 0.8, count: 8 };
  localStorage.setItem(storageKey('Camera B'), JSON.stringify(savedB));
  const write = jest.spyOn(Storage.prototype, 'setItem');
  const hook = renderHook(({ camera }) => useBeamOverlaySettings(camera), {
    initialProps: { camera: 'Camera A' }, wrapper: StrictMode,
  });
  act(() => hook.result.current[1]({ count: 2, opacity: 0.2 }));
  write.mockClear();
  hook.rerender({ camera: 'Camera B' });
  expect(hook.result.current[0]).toEqual(savedB);
  expect(write).not.toHaveBeenCalled();
  act(() => hook.result.current[1]((previous) => ({ ...previous, axes: false })));
  expect(JSON.parse(localStorage.getItem(storageKey('Camera B')))).toEqual({ ...savedB, axes: false });
  hook.rerender({ camera: 'Camera A' });
  expect(hook.result.current[0].count).toBe(2);
  expect(hook.result.current[0].opacity).toBe(0.2);
  expect(hook.result.current[0].axes).toBe(true);
});

test('invalid persisted data uses defaults and numeric limits stay bounded', () => {
  localStorage.setItem(storageKey('broken'), '{not-json');
  const hook = renderHook(({ camera }) => useBeamOverlaySettings(camera), {
    initialProps: { camera: 'broken' },
  });
  expect(hook.result.current[0]).toEqual(DEFAULT_BEAM_OVERLAY_SETTINGS);
  localStorage.setItem(storageKey('invalid'), JSON.stringify({ enabled: 'false', axes: null, count: 50, opacity: -1 }));
  hook.rerender({ camera: 'invalid' });
  expect(hook.result.current[0]).toEqual({ ...DEFAULT_BEAM_OVERLAY_SETTINGS, count: 9, opacity: 0 });
  act(() => hook.result.current[1]({ count: -3, opacity: 4 }));
  expect(hook.result.current[0].count).toBe(1);
  expect(hook.result.current[0].opacity).toBe(1);
  act(() => hook.result.current[1]({ count: Infinity, opacity: NaN }));
  expect(hook.result.current[0].count).toBe(3);
  expect(hook.result.current[0].opacity).toBe(0.12);
});

test('storage denial does not disable controls', () => {
  jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied'); });
  jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota'); });
  const hook = renderHook(() => useBeamOverlaySettings('Camera A'));
  expect(hook.result.current[0]).toEqual(DEFAULT_BEAM_OVERLAY_SETTINGS);
  act(() => hook.result.current[1]({ count: 5, opacity: 0.3 }));
  expect(hook.result.current[0].count).toBe(5);
  expect(hook.result.current[0].opacity).toBe(0.3);
});

test('collapsible controls update independent preferences and opacity affects only ellipses', () => {
  const Harness = () => {
    const [settings, setSettings] = useBeamOverlaySettings('Camera UI');
    return <BeamOverlaySettings settings={settings} setSettings={setSettings} />;
  };
  render(<Harness />);
  expect(screen.getByText('Beam overlay').closest('details')).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Beam overlay'));
  expect(screen.getByRole('checkbox', { name: 'Show overlays' })).toBeChecked();
  expect(screen.getByLabelText('Ellipse count')).toHaveValue(3);
  expect(screen.getByLabelText('Ellipse opacity')).toHaveValue('0.12');
  fireEvent.change(screen.getByLabelText('Ellipse opacity'), { target: { value: '0.75' } });
  expect(screen.getByLabelText('Ellipse opacity value')).toHaveTextContent('75%');
  expect(screen.getByRole('checkbox', { name: 'Gaussian axes' })).toBeChecked();
  expect(screen.queryByLabelText('Axes opacity')).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Ellipse count'), { target: { value: '12' } });
  expect(screen.getByLabelText('Ellipse count')).toHaveValue(9);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Gaussian ellipses' }));
  expect(screen.getByLabelText('Ellipse count')).toBeDisabled();
  expect(screen.getByLabelText('Ellipse opacity')).toBeDisabled();
  expect(screen.getByRole('checkbox', { name: 'Gaussian axes' })).toBeEnabled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show overlays' }));
  expect(screen.getByRole('checkbox', { name: 'Gaussian axes' })).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Show overlays' }));
  expect(screen.getByRole('checkbox', { name: 'Gaussian axes' })).toBeChecked();
  expect(JSON.parse(localStorage.getItem(storageKey('Camera UI'))).opacity).toBe(0.75);
});
