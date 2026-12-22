const LIGHT_MIN_NM = 350;
const LIGHT_MAX_NM = 750;

function median(values) {
  values.sort((a, b) => a - b);
  const midpoint = Math.floor(values.length / 2);
  return values.length % 2 ? values[midpoint] : (values[midpoint - 1] + values[midpoint]) / 2;
}

function noiseFloor(dark, wavelengths) {
  const differences = [];
  for (let i = 1; i < wavelengths.length; i += 1) {
    if (wavelengths[i - 1] >= LIGHT_MIN_NM && wavelengths[i] <= LIGHT_MAX_NM
      && Number.isFinite(dark[i]) && Number.isFinite(dark[i - 1])) {
      differences.push(dark[i] - dark[i - 1]);
    }
  }
  if (!differences.length) return 5;
  const center = median(differences);
  const mad = median(differences.map(value => Math.abs(value - center)));
  return Math.max(5, 5 * 1.4826 * mad / Math.SQRT2);
}

export function displayOd(wavelengths, row, spectra) {
  if (!Array.isArray(wavelengths) || row?.length !== wavelengths.length) return null;
  const sample = spectra.sample_detector;
  const tracks = [
    [spectra.background, spectra.signal, spectra.reference],
    [sample?.background, sample?.with_electrons, sample?.without_electrons],
  ];
  if (tracks.some(track => track.some(values => values?.length !== wavelengths.length))) return null;
  const floors = tracks.map(([dark]) => noiseFloor(dark, wavelengths));
  const result = row.map((value, index) => {
    const nm = wavelengths[index];
    if (!Number.isFinite(value) || !Number.isFinite(nm) || nm < LIGHT_MIN_NM || nm > LIGHT_MAX_NM) return null;
    return tracks.every(([dark, on, off], track) => [dark[index], on[index], off[index]].every(Number.isFinite)
      && Math.min(on[index], off[index]) - dark[index] >= floors[track]) ? value : null;
  });
  return result.some(Number.isFinite) ? result : null;
}

export function summarizeOd(entries, width) {
  if (!entries.length) return null;
  const mean = [];
  const low = [];
  const high = [];
  for (let index = 0; index < width; index += 1) {
    let count = 0;
    let sum = 0;
    let min = Infinity;
    let max = -Infinity;
    for (const { row } of entries) {
      const value = row[index];
      if (!Number.isFinite(value)) continue;
      count += 1;
      sum += value;
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
    mean.push(count ? sum / count : null);
    low.push(count ? min : null);
    high.push(count ? max : null);
  }
  return { mean, low, high };
}
