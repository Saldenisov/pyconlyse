import { fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import { ProfilePlot } from './PumpProbeVD2.API_BASE';
import { profileTicks } from './vd2ProfileAxes';
import useVd2OdBackground from './useVd2OdBackground';

function graph(pane) {
  const points = [3,0,-1,30,300].map((y,i) => ({x:190 + 52.5 * i,y}));
  return <ProfilePlot title={pane} pane={pane} axis="nm" zoomable scale={1} hideLegend
    series={[{id:'one', index:0, points, color:'blue'}]} />;
}

test('VD2 spectrum includes interior wavelength labels and grid lines that update on zoom', () => {
  render(graph('spectrum'));
  const ticks = screen.getByLabelText('X axis divisions');
  expect(ticks.querySelectorAll('line').length).toBeGreaterThanOrEqual(3);
  expect(within(ticks).getByText('300')).toBeVisible();
  expect(screen.getByText('190')).toBeVisible();
  expect(screen.getByText('400')).toBeVisible();
  expect(screen.queryByText('Log Y')).toBeNull();
  const original = ticks.textContent;
  fireEvent.click(screen.getByLabelText('Zoom in spectrum'));
  expect(ticks.textContent).not.toBe(original);
  fireEvent.click(screen.getByLabelText('Reset zoom spectrum'));
  expect(ticks.textContent).toBe(original);
  expect(profileTicks(0,0,500)).toEqual([]);
  expect(profileTicks(0,.002,340).length).toBeGreaterThan(1);
});

test('VD2 kinetics log keeps X, drops non-positive points and pans from the initial pointer coordinates', () => {
  const {container} = render(graph('kinetics'));
  const ticks = screen.getByLabelText('X axis divisions');
  const before = ticks.textContent;
  const path = container.querySelector('path');
  const original = path.getAttribute('d');
  fireEvent.click(screen.getByText('Log Y'));
  expect(ticks.textContent).toBe(before);
  expect(path.getAttribute('d')).not.toMatch(/NaN|Infinity/);
  expect(path.getAttribute('d').match(/M/g)).toHaveLength(2);
  fireEvent.click(screen.getByText('Pan'));
  const area = container.querySelector('.vd2-plot-interaction');
  area.getBoundingClientRect = () => ({left:0,top:0,width:500,height:300});
  const send = (name, x) => fireEvent(area, new MouseEvent(name,{bubbles:true,button:0,clientX:x,clientY:100}));
  send('pointerdown',100); send('pointermove',200); send('pointerup',200);
  expect(ticks.textContent).not.toBe(before);
  fireEvent.click(screen.getByLabelText('Reset zoom kinetics'));
  fireEvent.click(screen.getByText('Log Y'));
  expect(path.getAttribute('d')).toBe(original);
});

function Background() {
  const background = useVd2OdBackground(true, {status:'measure_flash', key:'new-gain',
    supports_flash_pause_confirmation:true});
  return <button onClick={background.retry}>{background.stage}</button>;
}

test('a live flash permit is left alone until the operator explicitly requests 10 dark frames', async () => {
  const original = global.fetch;
  const posts = [];
  global.fetch = jest.fn(async (_url, init) => {
    if (init?.method === 'POST') posts.push(JSON.parse(init.body));
    return {ok:true,json:async () => ({success:true,relay_requested:true})};
  });
  try {
    render(<Background />);
    const pause = await screen.findByText('pause_flash');
    expect(posts).toHaveLength(0);
    fireEvent.click(pause);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({allow_flash_pause:true,action:'measure',key:'new-gain'});
  } finally { global.fetch = original; }
});
