import React from 'react';
import { EventEmitter } from 'events';
import Plotly from 'plotly.js-dist';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import {
  DataBrowserWindow, DeviceConfigModal, HardwareModal, PlotlyChart, PlotPanel, SampleStageControl,
} from './components.PlotPanel';

jest.mock('plotly.js-dist', () => ({
  __esModule: true,
  default: { react: jest.fn(), purge: jest.fn(), Plots: { resize: jest.fn() } },
}));

test('plot panel renders its title, actions, details and body', () => {
  const exportTrace = jest.fn();
  const view = render(<PlotPanel
    title="Current OD"
    className="pp-panel-fill"
    actions={<button type="button" onClick={exportTrace}>Export trace</button>}
    headerDetails={<p>Delay 12 ps</p>}
  >
    <p>Current trace</p>
  </PlotPanel>);

  const panel = screen.getByText('', { selector: 'section.pp-panel' });
  expect(panel).toHaveClass('pp-panel', 'pp-panel-fill');
  const content = within(panel);
  expect(content.getByText('Current OD')).toBeVisible();
  expect(content.getByText('Delay 12 ps')).toBeVisible();
  expect(content.getByText('Current trace')).toBeVisible();
  fireEvent.click(content.getByRole('button', { name: 'Export trace' }));
  expect(exportTrace).toHaveBeenCalledTimes(1);

  view.rerender(<PlotPanel title="Current OD"><p>Updated trace</p></PlotPanel>);
  expect(content.queryByRole('button', { name: 'Export trace' })).not.toBeInTheDocument();
  expect(content.queryByText('Delay 12 ps')).not.toBeInTheDocument();
  expect(content.getByText('Updated trace')).toBeVisible();
});

test('sample stage accepts decimal-comma drafts, limits moves and follows new targets', () => {
  const props = {
    positionMm: 6.25, targetMm: 4, positions: [5, 85],
    onMove: jest.fn(), onStop: jest.fn(), onMarkerMove: jest.fn(), onOpenConfig: jest.fn(),
  };
  const view = render(<SampleStageControl {...props} />);
  const field = screen.getByRole('textbox', { name: 'Sample stage target/current mm' });

  expect(field).toHaveValue('4,00/6,25');
  fireEvent.change(field, { target: { value: '12,5/999' } });
  expect(field).toHaveValue('12,50/6,25');
  fireEvent.change(field, { target: { value: 'invalid/999' } });
  expect(field).toHaveValue('12,50/6,25');
  expect(props.onMove).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Move', exact: true }));
  expect(props.onMove).toHaveBeenLastCalledWith(12.5);

  fireEvent.change(field, { target: { value: '-3/6,25' } });
  expect(field).toHaveValue('0,00/6,25');
  fireEvent.click(screen.getByRole('button', { name: 'Move', exact: true }));
  expect(props.onMove).toHaveBeenLastCalledWith(0);

  fireEvent.click(screen.getByRole('button', { name: 'P2 85,00' }));
  expect(props.onMove).toHaveBeenLastCalledWith(78);
  expect(field).toHaveValue('78,00/6,25');

  fireEvent.click(screen.getByRole('button', { name: 'Stop', exact: true }));
  expect(props.onStop).toHaveBeenCalledTimes(1);

  view.rerender(<SampleStageControl {...props} positionMm={9} targetMm={11} />);
  expect(field).toHaveValue('11,00/9,00');
  fireEvent.change(field, { target: { value: '/9,00' } });
  expect(field).toHaveValue('0,00/9,00');
  expect(props.onMove).toHaveBeenCalledTimes(3);
});

test('stage context menus edit configuration or capture the current marker position', () => {
  const onOpenConfig = jest.fn();
  const onMarkerMove = jest.fn();
  const onMove = jest.fn();
  render(<SampleStageControl positionMm={6.25} targetMm={4} positions={[5, 10]}
    onOpenConfig={onOpenConfig} onMarkerMove={onMarkerMove} onMove={onMove} onStop={jest.fn()} />);

  fireEvent.contextMenu(screen.getByRole('button', { name: 'P2 10,00' }));
  expect(onMarkerMove).toHaveBeenCalledWith(1, 6.25);
  expect(onOpenConfig).not.toHaveBeenCalled();
  expect(onMove).not.toHaveBeenCalled();

  fireEvent.contextMenu(screen.getByText('Sample translation stage'));
  expect(onOpenConfig).toHaveBeenCalledTimes(1);
  expect(onOpenConfig).toHaveBeenLastCalledWith('sampleStage');
  fireEvent.contextMenu(screen.getByText('', { selector: 'section.pp-sample-stage' }));
  expect(onOpenConfig).toHaveBeenCalledTimes(2);
  expect(onOpenConfig).toHaveBeenLastCalledWith('sampleStage');
});

const config = {
  sampleStage: { label: 'Sample stage', enabled: true },
  spectrometer: {
    label: 'Spectrometer', enabled: false, powerOn: false,
    tangoDevice: 'optics/spectrometer/read', netioDevice: 'power/optics/netio',
  },
};

test('sample configuration keeps device edits local and clamps parsed preset positions', () => {
  const props = {
    deviceKey: 'sampleStage', config, samplePositions: [5, 10],
    onChange: jest.fn(), onSamplePositionsChange: jest.fn(), onClose: jest.fn(),
  };
  render(<DeviceConfigModal {...props} />);

  expect(screen.getByText('EMULATOR ONLINE')).toBeVisible();
  expect(screen.getByText('ON / READY')).toBeVisible();
  const aggregator = screen.getByRole('textbox', { name: 'OWIS aggregator' });
  const axis = screen.getByRole('spinbutton', { name: 'axis', exact: true });
  const axisDevice = screen.getByRole('textbox', { name: 'axis device' });
  const hardwareLabel = screen.getByRole('textbox', { name: 'hardware label' });
  expect(aggregator).toHaveValue('');
  expect(axis).toHaveValue(1);

  fireEvent.change(aggregator, { target: { value: 'motion/owis/test' } });
  fireEvent.change(axis, { target: { value: '3' } });
  fireEvent.change(axis, { target: { value: '' } });
  fireEvent.change(axisDevice, { target: { value: 'motion/sample/test' } });
  fireEvent.change(hardwareLabel, { target: { value: 'Test axis' } });
  fireEvent.click(screen.getByRole('button', { name: 'Disable', exact: true }));
  expect(props.onChange.mock.calls).toEqual([
    [{ ...config, sampleStage: { ...config.sampleStage, tangoDevice: 'motion/owis/test' } }],
    [{ ...config, sampleStage: { ...config.sampleStage, axis: 3 } }],
    [{ ...config, sampleStage: { ...config.sampleStage, axis: 1 } }],
    [{ ...config, sampleStage: { ...config.sampleStage, backendDeviceName: 'motion/sample/test' } }],
    [{ ...config, sampleStage: { ...config.sampleStage, hardwareLabel: 'Test axis' } }],
    [{ ...config, sampleStage: { ...config.sampleStage, enabled: false } }],
  ]);

  const positions = screen.getByRole('textbox', { name: 'positions, mm' });
  fireEvent.change(positions, { target: { value: 'no positions' } });
  expect(props.onSamplePositionsChange).not.toHaveBeenCalled();
  fireEvent.change(positions, { target: { value: '-2 mm\n12,5 mm\ninvalid\n82 mm' } });
  expect(props.onSamplePositionsChange).toHaveBeenCalledWith([0, 12.5, 78]);

  fireEvent.click(screen.getByText('Sample stage', { exact: true }));
  expect(props.onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('', { selector: '.pp-modal-backdrop' }));
  fireEvent.click(screen.getByRole('button', { name: 'Close', exact: true }));
  expect(props.onClose).toHaveBeenCalledTimes(2);
});

test('spectrometer configuration shows the power device and handles enable and power separately', () => {
  const onChange = jest.fn();
  const view = render(<DeviceConfigModal deviceKey="spectrometer" config={config} onChange={onChange} />);

  expect(screen.getByText('DISABLED')).toBeVisible();
  expect(screen.getByText('OFFLINE')).toBeVisible();
  expect(screen.getByText('NETIO OFF')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Tango device' })).toHaveValue('optics/spectrometer/read');
  expect(screen.queryByRole('spinbutton', { name: 'axis' })).not.toBeInTheDocument();

  fireEvent.change(screen.getByRole('textbox', { name: 'NETIO power device' }), {
    target: { value: 'power/lab/netio' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Enable', exact: true }));
  fireEvent.click(screen.getByRole('button', { name: 'Power on', exact: true }));
  expect(onChange.mock.calls).toEqual([
    [{ ...config, spectrometer: { ...config.spectrometer, netioDevice: 'power/lab/netio' } }],
    [{ ...config, spectrometer: { ...config.spectrometer, enabled: true } }],
    [{ ...config, spectrometer: { ...config.spectrometer, powerOn: true } }],
  ]);

  view.rerender(<DeviceConfigModal deviceKey="spectrometer"
    config={{ ...config, spectrometer: { ...config.spectrometer, powerOn: true, netioDevice: undefined } }} />);
  expect(screen.getByRole('button', { name: 'Power off', exact: true })).toBeVisible();
  expect(screen.getByText('NETIO ON')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'NETIO power device' })).toHaveValue('');

  view.rerender(<DeviceConfigModal deviceKey="missing" config={config} />);
  expect(screen.queryByRole('button', { name: 'Close', exact: true })).not.toBeInTheDocument();
  view.rerender(<DeviceConfigModal config={config} />);
  expect(screen.queryByRole('button', { name: 'Close', exact: true })).not.toBeInTheDocument();
});

const paths = {
  root: '/DATA_VD',
  parent: '/DATA_VD/2026',
  path: '/DATA_VD/2026/water',
  file: '/DATA_VD/2026/water/ABS.h5',
  folder: '/DATA_VD/2026/water/reference',
};

test('data browser selects files and folders and opens or loads the correct entry', () => {
  const props = {
    open: true, root: paths.root, path: paths.path, parent: paths.parent,
    topPath: paths.parent, selectedPath: paths.file, sampleName: 'water',
    entries: [
      { path: paths.folder, name: 'reference', is_dir: true },
      { path: paths.file, name: 'ABS.h5', is_file: true, size_bytes: 2048 },
    ],
    onClose: jest.fn(), onRefresh: jest.fn(), onOpenPath: jest.fn(), onSelectPath: jest.fn(),
    onSetTopFolder: jest.fn(), onLoadFile: jest.fn(), onCreateFolder: jest.fn(),
  };
  render(<DataBrowserWindow {...props} />);

  expect(screen.getByText('2.0 kB')).toBeVisible();
  const reference = screen.getByRole('button', { name: /DIR reference/ });
  const absorption = screen.getByRole('button', { name: /FILE ABS\.h5/ });
  fireEvent.click(reference);
  fireEvent.click(absorption);
  expect(props.onSelectPath.mock.calls).toEqual([[paths.folder], [paths.file]]);
  expect(props.onOpenPath).not.toHaveBeenCalled();
  expect(props.onLoadFile).not.toHaveBeenCalled();

  fireEvent.doubleClick(reference);
  fireEvent.doubleClick(absorption);
  fireEvent.click(screen.getByRole('button', { name: 'Root', exact: true }));
  fireEvent.click(screen.getByRole('button', { name: 'Up', exact: true }));
  expect(props.onOpenPath.mock.calls).toEqual([[paths.folder], [paths.root], [paths.parent]]);
  expect(props.onLoadFile).toHaveBeenCalledWith(paths.file);

  fireEvent.click(screen.getByRole('button', { name: 'Set top folder' }));
  fireEvent.click(screen.getByRole('button', { name: 'New sample' }));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(props.onSetTopFolder).toHaveBeenCalledWith(paths.path);
  expect(props.onCreateFolder).toHaveBeenCalledWith('water');
  expect(props.onRefresh).toHaveBeenCalledTimes(1);
  expect(props.onClose).toHaveBeenCalledTimes(1);
});

test('embedded browser disables actions on pending reads and shows an empty or failed result', () => {
  const props = { open: true, embedded: true, entries: [], sampleName: '  ' };
  const view = render(<>
    <button id="pp-tab-files" role="tab">Files</button>
    <DataBrowserWindow {...props} loading />
  </>);

  const browser = within(screen.getByRole('tabpanel', { name: 'Files' }));
  expect(browser.getByText('Loading...')).toBeVisible();
  expect(browser.getByRole('button', { name: 'Refresh' })).toBeDisabled();
  expect(browser.getByRole('button', { name: 'Up' })).toBeDisabled();
  expect(browser.getByRole('button', { name: 'New sample' })).toBeDisabled();

  view.rerender(<>
    <button id="pp-tab-files" role="tab">Files</button>
    <DataBrowserWindow {...props} error="Cannot read this folder" />
  </>);
  expect(browser.queryByText('Loading...')).not.toBeInTheDocument();
  expect(browser.getByText('Empty')).toBeVisible();
  expect(browser.getByText('Cannot read this folder')).toBeVisible();
  expect(browser.getByRole('button', { name: 'Refresh' })).toBeEnabled();
  expect(browser.getByRole('button', { name: 'Root' })).toBeDisabled();
  expect(browser.getByRole('button', { name: 'Set top folder' })).toBeDisabled();
  expect(browser.getByText('not selected', { exact: false })).toBeVisible();

  const setTopFolder = jest.fn();
  view.rerender(<DataBrowserWindow {...props} embedded={false} root={paths.root} onSetTopFolder={setTopFolder} />);
  fireEvent.click(screen.getByRole('button', { name: 'Set top folder' }));
  expect(setTopFolder).toHaveBeenCalledWith(paths.root);

  view.rerender(<DataBrowserWindow open={false} />);
  expect(screen.queryByRole('button', { name: 'Set top folder' })).not.toBeInTheDocument();
});

const channels = [
  { key: 'lamp', label: 'Source lamp', device: 'pdu', outputId: 1 },
  { key: 'camera', label: 'Camera power', device: 'pdu', outputId: 2 },
  { key: 'unread', label: 'Unmeasured stage', device: 'unknown-pdu', outputId: 2 },
];
const tangoServers = [
  { key: 'camera', label: 'Camera server', device: 'optics/camera/test' },
  { key: 'optional', label: 'Optional server', note: 'Set up a device first' },
  { key: 'unread', label: 'Unmeasured server', device: 'motion/axis/test' },
];
const hardware = {
  open: true, channels, tangoServers,
  devices: { pdu: { outputs: [{ id: 1, state: '1' }, { id: 2, state: 0 }] } },
  tangoStates: { 'optics/camera/test': { state: 'ON', ok: true, error: 'Last poll was delayed' } },
};

test('hardware dialog routes only enabled channel and server actions to callbacks', () => {
  const props = {
    ...hardware, onClose: jest.fn(), onRefresh: jest.fn(), onToggle: jest.fn(),
    onBulkPower: jest.fn(), onStartTango: jest.fn(), onRestartTango: jest.fn(),
  };
  const view = render(<HardwareModal {...props} error="Outlet read failed" tangoError="Status check delayed" />);

  expect(screen.getByText('Outlet read failed')).toBeVisible();
  expect(screen.getByText('Status check delayed')).toBeVisible();
  expect(screen.getByText('Last poll was delayed')).toBeVisible();
  expect(screen.getByText('NOT CONFIGURED')).toBeVisible();
  expect(screen.getByText('UNKNOWN', { selector: '.pp-tango-row strong' })).toBeVisible();
  const lamp = screen.getByRole('button', { name: /Source lamp.*ON/ });
  const camera = screen.getByRole('button', { name: /Camera power.*OFF/ });
  expect(screen.getByRole('button', { name: /Unmeasured stage.*UNKNOWN/ })).toBeDisabled();
  fireEvent.click(lamp);
  fireEvent.click(camera);
  expect(props.onToggle.mock.calls).toEqual([[channels[0], false], [channels[1], true]]);

  fireEvent.click(screen.getByRole('button', { name: 'Turn all necessary ON' }));
  fireEvent.click(screen.getByRole('button', { name: 'Turn all OFF' }));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(props.onBulkPower.mock.calls).toEqual([[true], [false]]);
  expect(props.onRefresh).toHaveBeenCalledTimes(1);

  const [start, disabledStart] = screen.getAllByRole('button', { name: 'Start', exact: true });
  const [restart, disabledRestart] = screen.getAllByRole('button', { name: 'Restart', exact: true });
  expect(disabledStart).toBeDisabled();
  expect(disabledRestart).toBeDisabled();
  fireEvent.click(start);
  fireEvent.click(restart);
  expect(props.onStartTango).toHaveBeenCalledWith(tangoServers[0]);
  expect(props.onRestartTango).toHaveBeenCalledWith(tangoServers[0]);

  fireEvent.click(screen.getByText('Hardware', { exact: true }));
  fireEvent.keyDown(window, { key: 'Enter' });
  expect(props.onClose).not.toHaveBeenCalled();
  fireEvent.keyDown(window, { key: 'Escape' });
  fireEvent.click(screen.getByText('', { selector: '.pp-modal-backdrop' }));
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(props.onClose).toHaveBeenCalledTimes(3);

  view.rerender(<HardwareModal {...props} open={false} />);
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(props.onClose).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
});

test('hardware dialog locks actions while refreshing readbacks', () => {
  render(<HardwareModal {...hardware} loading tangoLoading />);

  expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Turn all necessary ON' })).toBeDisabled();
  expect(screen.getByRole('button', { name: /Source lamp.*ON/ })).toBeDisabled();
  expect(screen.getAllByRole('button', { name: 'Start', exact: true })[0]).toBeDisabled();
  expect(screen.getAllByRole('button', { name: 'Restart', exact: true })[0]).toBeDisabled();
});

describe('PlotlyChart', () => {
  beforeEach(() => {
    Plotly.react.mockReset().mockResolvedValue(undefined);
    Plotly.purge.mockReset();
    Plotly.Plots.resize.mockReset();
  });

  test('updates data and event ownership and releases Plotly and window listeners on unmount', () => {
    const emitter = new EventEmitter();
    Plotly.react.mockImplementationOnce((node) => {
      node.on = emitter.on.bind(emitter);
      node.removeListener = emitter.removeListener.bind(emitter);
      return Promise.resolve();
    });
    const data = [{ x: [1], y: [3] }];
    const layout = { title: 'First trace' };
    const plotConfig = { responsive: true };
    const onInteraction = jest.fn();
    const onSelected = jest.fn();
    const onPointerEnter = jest.fn();
    const onPointerLeave = jest.fn();
    const view = render(<PlotlyChart className="spectrum-chart" data={data} layout={layout} config={plotConfig}
      onInteraction={onInteraction} onSelected={onSelected}
      onPointerEnter={onPointerEnter} onPointerLeave={onPointerLeave} />);

    const plot = screen.getByText('', { selector: '.spectrum-chart' });
    expect(Plotly.react).toHaveBeenCalledWith(plot, data, layout, plotConfig);
    fireEvent.mouseEnter(plot);
    fireEvent.mouseLeave(plot);
    expect(onPointerEnter).toHaveBeenCalledTimes(1);
    expect(onPointerLeave).toHaveBeenCalledTimes(1);

    const events = [
      'plotly_hover', 'plotly_unhover', 'plotly_selecting', 'plotly_selected',
      'plotly_relayouting', 'plotly_relayout',
    ];
    const selection = { range: { x: [1, 4] } };
    events.forEach(event => emitter.emit(event, event === 'plotly_selected' ? selection : event));
    expect(onInteraction.mock.calls).toEqual(events.map(event => [event === 'plotly_selected' ? selection : event]));
    expect(onSelected).toHaveBeenCalledWith(selection);

    const nextInteraction = jest.fn();
    const nextSelected = jest.fn();
    const nextData = [{ x: [2], y: [4] }];
    view.rerender(<PlotlyChart className="spectrum-chart" data={nextData} layout={layout} config={plotConfig}
      onInteraction={nextInteraction} onSelected={nextSelected} />);
    expect(Plotly.react).toHaveBeenLastCalledWith(plot, nextData, layout, plotConfig);
    emitter.emit('plotly_selected', selection);
    expect(onInteraction).toHaveBeenCalledTimes(events.length);
    expect(onSelected).toHaveBeenCalledTimes(1);
    expect(nextInteraction).toHaveBeenCalledWith(selection);
    expect(nextSelected).toHaveBeenCalledWith(selection);

    fireEvent(window, new Event('resize'));
    expect(Plotly.Plots.resize).toHaveBeenCalledWith(plot);

    view.unmount();
    emitter.emit('plotly_selected', selection);
    fireEvent(window, new Event('resize'));
    expect(nextInteraction).toHaveBeenCalledTimes(1);
    expect(nextSelected).toHaveBeenCalledTimes(1);
    expect(emitter.eventNames()).toEqual([]);
    expect(Plotly.Plots.resize).toHaveBeenCalledTimes(1);
    expect(Plotly.purge).toHaveBeenCalledTimes(1);
    expect(Plotly.purge).toHaveBeenCalledWith(plot);
  });

  test('supports optional chart listeners and tolerates Plotly removing its event API during purge', () => {
    const emitter = new EventEmitter();
    Plotly.react.mockImplementationOnce((node) => {
      node.on = emitter.on.bind(emitter);
      node.removeListener = emitter.removeListener.bind(emitter);
      return Promise.resolve();
    });
    Plotly.purge.mockImplementationOnce((node) => {
      emitter.removeAllListeners();
      delete node.removeListener;
    });
    const data = [{ x: [1], y: [3] }];
    const layout = { title: 'Trace' };
    const plotConfig = { responsive: true };
    const onSelected = jest.fn();
    const onInteraction = jest.fn();
    const view = render(<PlotlyChart data={data} layout={layout} config={plotConfig} onSelected={onSelected} />);

    const selection = { range: { x: [1, 4] } };
    emitter.emit('plotly_selected', selection);
    expect(onSelected).toHaveBeenCalledWith(selection);
    expect(emitter.listenerCount('plotly_hover')).toBe(0);

    view.rerender(<PlotlyChart data={data} layout={layout} config={plotConfig} onInteraction={onInteraction} />);
    emitter.emit('plotly_selected', selection);
    expect(onSelected).toHaveBeenCalledTimes(1);
    expect(onInteraction).toHaveBeenCalledWith(selection);

    view.unmount();
    expect(Plotly.purge).toHaveBeenCalledTimes(1);
    expect(emitter.eventNames()).toEqual([]);
  });

  test('continues rendering after a rejected Plotly update and detaches resize even if purge throws', async () => {
    Plotly.react.mockRejectedValueOnce(new Error('Plot unavailable'));
    Plotly.purge.mockImplementationOnce(() => { throw new Error('Already purged'); });
    const view = render(<PlotlyChart className="spectrum-chart" data={[]} layout={{}} config={{}} />);
    const plot = screen.getByText('', { selector: '.spectrum-chart' });
    await waitFor(() => expect(Plotly.react).toHaveBeenCalledTimes(1));

    const data = [{ x: [1, 2], y: [3, 5] }];
    const layout = { title: 'Recovered trace' };
    const plotConfig = { staticPlot: true };
    view.rerender(<PlotlyChart className="spectrum-chart" data={data} layout={layout} config={plotConfig} />);
    expect(Plotly.react).toHaveBeenLastCalledWith(plot, data, layout, plotConfig);

    view.unmount();
    fireEvent(window, new Event('resize'));
    expect(Plotly.purge).toHaveBeenCalledWith(plot);
    expect(Plotly.Plots.resize).not.toHaveBeenCalled();
  });
});
