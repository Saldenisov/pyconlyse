import React from 'react';

const GRIP_SIZE = 7;
const MIN_BAND_SIZE = 4;

function displayBand(first, last) {
  const size = Math.max(MIN_BAND_SIZE, Math.abs(last - first));
  const start = (first + last - size) / 2;
  return { start, size, forward: first <= last };
}

export default function TreatmentSelectionBands({ x1, x2, y1, y2, metrics, disabled, onDrag }) {
  const { xOffset, yOffset, innerWidth, innerHeight } = metrics;
  const x = displayBand(x1, x2);
  const y = displayBand(y1, y2);
  const columns = { left: x.start, width: x.size };
  const rows = { top: y.start, height: y.size };
  const fullWidth = { left: xOffset, width: innerWidth };
  const fullHeight = { top: yOffset, height: innerHeight };

  function resizeGrip(axis, band, leading) {
    const position = leading ? band.start - GRIP_SIZE : band.start + band.size;
    const style = axis === 'x'
      ? { ...fullHeight, left: position, width: GRIP_SIZE }
      : { ...fullWidth, top: position, height: GRIP_SIZE };
    const mode = leading === band.forward ? 'start' : 'end';
    return <span className={`selection-region-handle selection-region-handle-${axis} ${leading ? 'is-leading' : 'is-trailing'}`}
      style={style} onPointerDown={(event) => onDrag(event, axis, mode)} />;
  }

  return <div className={`selection-bands${disabled ? ' is-disabled' : ''}`}>
    <div className="selection-region selection-region-x" title="Move wavelength range"
      style={{ ...columns, ...fullHeight }} onPointerDown={(event) => onDrag(event, 'x', 'move')} />
    <div className="selection-region selection-region-y" title="Move delay range"
      style={{ ...rows, ...fullWidth }} onPointerDown={(event) => onDrag(event, 'y', 'move')} />
    <div className="selection-region selection-region-center" title="Move both ranges"
      style={{ ...columns, ...rows }} onPointerDown={(event) => onDrag(event, 'both', 'move')} />
    {resizeGrip('x', x, true)}
    {resizeGrip('x', x, false)}
    {resizeGrip('y', y, true)}
    {resizeGrip('y', y, false)}
  </div>;
}
