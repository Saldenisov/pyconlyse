import { fireEvent, render, screen } from '@testing-library/react';
import VD2ImageStage from './components/VD2ImageStage';
import { ProfilePlot } from './PumpProbeVD2.API_BASE';

test('zooming the image keeps the ROI and frame on a common transform across live updates', () => {
  const image = frame => <VD2ImageStage>
    <canvas className="vd2-preview-canvas" data-frame={frame} />
    <svg className="vd2-roi-overlay" />
  </VD2ImageStage>;
  const { container, rerender } = render(image(1));
  const stage = container.firstChild;
  stage.getBoundingClientRect = () => ({ left: 10, top: 20, width: 400, height: 200 });
  const transform = () => stage.style.getPropertyValue('--image-transform');
  const initial = transform();
  expect(fireEvent.wheel(stage.querySelector('svg'), {
    deltaY: -120, clientX: 110, clientY: 120, cancelable: true,
  })).toBe(false);
  const zoomed = transform();
  expect(zoomed).not.toBe(initial);
  rerender(image(2));
  expect(transform()).toBe(zoomed);
  fireEvent.click(screen.getByLabelText('Reset image zoom'));
  expect(transform()).toBe(initial);
});

test.each(['kinetics', 'spectrum'])('%s wheel preserves the cursor anchor and resets', pane => {
  const series = [{ id: 'a', index: 0, points: [{ x: 0, y: 0 }, { x: 10, y: 10 }] }];
  const { container } = render(<ProfilePlot title={pane} pane={pane} series={series} scale={1} hideLegend />);
  const svg = screen.getByRole('img');
  svg.querySelector('rect').getBoundingClientRect = () => ({ left: 50, top: 10, width: 400, height: 200 });
  const curve = () => container.querySelector('path').getAttribute('d');
  const original = curve();
  expect(fireEvent.wheel(svg, { clientX: 50, clientY: 210, deltaY: -120, cancelable: true })).toBe(false);
  expect(curve().split('L')[0]).toBe(original.split('L')[0]);
  expect(curve().split('L')[1]).not.toBe(original.split('L')[1]);
  fireEvent.doubleClick(svg);
  expect(curve()).toBe(original);
});
