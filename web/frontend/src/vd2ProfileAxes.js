// Choose round divisions in data units and reserve space for both endpoint labels.
export function profileTicks(low, high, pixels) {
  const range = high - low;
  if (!(range > 0) || !Number.isFinite(range)) return [];
  const target = range / Math.max(3, Math.min(12, Math.floor(pixels / 62)));
  const power = 10 ** Math.floor(Math.log10(target));
  const step = [1, 2, 2.5, 5, 10].map(v => v * power).find(v => v >= target) || target;
  const edge = Math.min(0.25, 49 / Math.max(1, pixels)) * range;
  const start = Math.ceil((low + edge) / step);
  const result = [];
  for (let i = 0; i < 16; i++) {
    const value = (start + i) * step;
    if (value > high - edge) break;
    result.push(Number(value.toPrecision(10)));
  }
  return result.length ? result : [(low + high) / 2];
}

export function profileLabel(value) {
  return Number(value.toPrecision(6));
}
