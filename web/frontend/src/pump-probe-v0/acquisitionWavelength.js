export const ACQUISITION_WAVELENGTH_RANGE = [350, 750];

export function acquisitionWavelengthLayout(layout) {
  return {
    ...layout,
    xaxis: { ...layout.xaxis, range: ACQUISITION_WAVELENGTH_RANGE, autorange: false },
  };
}
