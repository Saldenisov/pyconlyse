export function phaseSpectra(wavelengths, spectra, includeDark) {
  const sample = spectra?.sample_detector;
  if (!wavelengths?.length || !sample || !spectra.background_available) return null;

  const phases = [
    { name: 'Ie', color: '#f05d5e', sampleColor: '#a78bfa', values: [sample.with_electrons, spectra.signal] },
    { name: 'BG', color: '#f1c84b', sampleColor: '#f1c84b', values: [sample.background, spectra.background] },
    { name: 'I0', color: '#33c5ff', sampleColor: '#f252c4', values: [sample.without_electrons, spectra.reference] },
  ];
  if (phases.some(({ values }) => values.some(track => track?.length !== wavelengths.length))) return null;

  const dark = phases[1].values;
  return phases.filter(({ name }) => includeDark || name !== 'BG').flatMap(({ name, color, sampleColor, values }) => (
    values.map((track, index) => ({
      x: wavelengths,
      y: includeDark ? track : track.map((value, pixel) => (
        Number.isFinite(value) && Number.isFinite(dark[index][pixel]) ? value - dark[index][pixel] : null
      )),
      type: 'scatter',
      mode: 'lines',
      name: `${name} · ${index === 0 ? 'Sample' : 'Reference'}`,
      line: { color: index === 0 ? sampleColor : color,
        width: 2, dash: 'solid' },
    }))
  ));
}
