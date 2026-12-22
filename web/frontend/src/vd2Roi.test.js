import { activeOdRoi, roiProfiles } from './vd2Roi';
import { buildLut, decodePreviewPixels } from './vd2PreviewPixels';

const preview = { width: 3, height: 2, pixels_b64: btoa(String.fromCharCode(1, 2, 4, 10, 20, 40)) };
const roi = { id: 's', x0: 4, x1: 1, y0: 1, y1: -3 };

test('bounded inclusive selection has the same OD key and photon profile on either transport', () => {
  const expected = {
    spectrum: [11, 22], kinetics: [3, 30], bounds: { x0: 1, x1: 2, y0: 0, y1: 1 },
  };
  expect(activeOdRoi([roi], 's', 3, 2)).toEqual({ id: 's', key: '1,2,0,1' });
  expect(roiProfiles(preview, roi)).toEqual(expected);
  const pixels = Uint8Array.of(1, 2, 4, 10, 20, 40);
  expect(roiProfiles({ ...preview, pixels, pixels_b64: '' }, roi)).toEqual(expected);
});

test('decode cache belongs to one frame and truncated frames cannot produce a profile', () => {
  expect(decodePreviewPixels(preview)).toBe(decodePreviewPixels(preview));
  expect(roiProfiles({ ...preview, pixels_b64: btoa('x') }, roi)).toBeNull();
  expect(roiProfiles({ ...preview, pixels_b64: btoa('123456') }, roi).kinetics).toEqual([50.5, 53.5]);
});

test('OD color table keeps invalid pixels, zero and both extremes distinct', () => {
  const lut = buildLut('od', 0, 255);
  const rgb = i => Array.from(lut.slice(3 * i, 3 * i + 3));
  expect([0, 1, 128, 255].map(rgb)).toEqual([[25, 27, 32], [38, 89, 190], [242, 242, 242], [192, 34, 57]]);
});
