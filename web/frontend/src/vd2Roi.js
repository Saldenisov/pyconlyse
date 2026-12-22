import { clamp, decodePreviewPixels } from './vd2PreviewPixels';

const ROI_TOOLS = {
  vertical: { label: 'Vertical', color: '#f1c84b', profile: 'Kinetics' },
  horizontal: { label: 'Horizontal', color: '#61c7ec', profile: 'Spectrum' },
  rectangle: { label: 'Rectangle', color: '#ec76c1', profile: 'Both' },
};

function roiBounds(roi, width, height) {
  const x0 = clamp(Math.min(roi.x0, roi.x1), 0, width - 1);
  const x1 = clamp(Math.max(roi.x0, roi.x1), 0, width - 1);
  const y0 = clamp(Math.min(roi.y0, roi.y1), 0, height - 1);
  const y1 = clamp(Math.max(roi.y0, roi.y1), 0, height - 1);
  return { x0, x1, y0, y1 };
}

export function activeOdRoi(rois, selectedId, width, height) {
  const roi = rois.find(item => item.id === selectedId) || rois.at(-1);
  return roi && { id: roi.id, key: Object.values(roiBounds(roi, width, height)).join(',') };
}

function roiProfiles(preview, roi) {
  const pixels = decodePreviewPixels(preview);
  if (!pixels || !roi) return null;
  const { width, height } = preview;
  const { x0, x1, y0, y1 } = roiBounds(roi, width, height);
  const spectrum = [];
  const kinetics = [];

  for (let x = x0; x <= x1; x += 1) {
    let sum = 0;
    for (let y = y0; y <= y1; y += 1) sum += pixels[y * width + x];
    spectrum.push(sum / (y1 - y0 + 1));
  }
  for (let y = y0; y <= y1; y += 1) {
    let sum = 0;
    for (let x = x0; x <= x1; x += 1) sum += pixels[y * width + x];
    kinetics.push(sum / (x1 - x0 + 1));
  }
  return { spectrum, kinetics, bounds: { x0, x1, y0, y1 } };
}

const ROI_COLORS = ['#ffe176', '#70e7ff', '#f38fb9', '#9ee480', '#c6a0ff', '#ffab70'];

const roiColor = index => ROI_COLORS[index % ROI_COLORS.length];

export function updateRoisFromBounds(rois, id, next, linked, width, height) {
  const selected = rois.find(roi => roi.id === id);
  if (!selected) return rois;
  const old = roiBounds(selected, width, height);
  if (linked && next.x0 - old.x0 === next.x1 - old.x1 && next.y0 - old.y0 === next.y1 - old.y1) {
    const movableX = rois.filter(roi => roi.type !== 'horizontal').map(roi => roiBounds(roi, width, height));
    const movableY = rois.filter(roi => roi.type !== 'vertical').map(roi => roiBounds(roi, width, height));
    const dx = movableX.length ? clamp(next.x0 - old.x0, -Math.min(...movableX.map(b => b.x0)), width - 1 - Math.max(...movableX.map(b => b.x1))) : 0;
    const dy = movableY.length ? clamp(next.y0 - old.y0, -Math.min(...movableY.map(b => b.y0)), height - 1 - Math.max(...movableY.map(b => b.y1))) : 0;
    return rois.map(roi => ({ ...roi, x0: roi.x0 + (roi.type === 'horizontal' ? 0 : dx), x1: roi.x1 + (roi.type === 'horizontal' ? 0 : dx),
      y0: roi.y0 + (roi.type === 'vertical' ? 0 : dy), y1: roi.y1 + (roi.type === 'vertical' ? 0 : dy) }));
  }
  return rois.map(roi => {
    if (roi.id === id) return { ...roi, ...roiBounds(next, width, height) };
    if (!linked) return roi;
    const bounds = roiBounds(roi, width, height);
    const adjusted = Object.fromEntries(Object.keys(bounds).map(key => [key, bounds[key] + next[key] - old[key]]));
    if (roi.type === 'vertical') { adjusted.y0 = 0; adjusted.y1 = height - 1; }
    if (roi.type === 'horizontal') { adjusted.x0 = 0; adjusted.x1 = width - 1; }
    return { ...roi, ...roiBounds(adjusted, width, height) };
  });
}

export { ROI_TOOLS, roiBounds, roiProfiles, ROI_COLORS, roiColor };
