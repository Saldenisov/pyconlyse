import { useEffect, useRef } from 'react';
import Plotly from 'plotly.js-dist';
import SampleStageControl from './SampleStageControl';
import { SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM, clamp, formatBytes, displayPathTail, parseSamplePositionsText } from './shared';

function PlotPanel({ title, children, className = '', leading = null, actions = null, headerDetails = null }) {
  return (
    <section className={`pp-panel ${className}`.trim()}>
      <div className="pp-panel-title">
        {leading}
        <span>{title}</span>
        {actions ? <div className="pp-panel-actions">{actions}</div> : null}
      </div>
      {headerDetails ? <div className="pp-panel-header-details">{headerDetails}</div> : null}
      {children}
    </section>
  );
}

function DeviceConfigModal({
  deviceKey,
  config,
  onChange,
  samplePositions,
  onSamplePositionsChange,
  onClose,
}) {
  if (!deviceKey) {
    return null;
  }
  const device = config[deviceKey];
  if (!device) {
    return null;
  }
  const setDeviceField = (field, value) => {
    onChange({
      ...config,
      [deviceKey]: {
        ...device,
        [field]: value,
      },
    });
  };

  return (
    <div className="pp-modal-backdrop" onClick={onClose}>
      <section className="pp-device-modal" onClick={(event) => event.stopPropagation()}>
        <div className="pp-device-modal-title">
          <span>{device.label}</span>
          <button data-help="Close device settings." type="button" onClick={onClose}>Close</button>
        </div>
        <div className="pp-device-status">
          <div><span>Tango server</span>{device.enabled ? 'EMULATOR ONLINE' : 'DISABLED'}</div>
          <div><span>Device state</span>{device.enabled ? 'ON / READY' : 'OFFLINE'}</div>
          {deviceKey === 'spectrometer' && (
            <div><span>Power</span>{device.powerOn ? 'NETIO ON' : 'NETIO OFF'}</div>
          )}
        </div>
        <label>
          {deviceKey === 'delayLine' || deviceKey === 'sampleStage' ? 'OWIS aggregator' : 'Tango device'}
          <input data-help="Tango address used to connect to this instrument."
            type="text"
            value={device.tangoDevice || ''}
            onChange={(event) => setDeviceField('tangoDevice', event.target.value)}
          />
        </label>
        {(deviceKey === 'delayLine' || deviceKey === 'sampleStage') && (
          <>
            <label>
              axis
              <input data-help="Axis number on the configured controller."
                type="number"
                min="1"
                max="4"
                value={device.axis || 1}
                onChange={(event) => setDeviceField('axis', Number(event.target.value) || 1)}
              />
            </label>
            <label>
              axis device
              <input data-help="Backend device name for this axis."
                type="text"
                value={device.backendDeviceName || ''}
                onChange={(event) => setDeviceField('backendDeviceName', event.target.value)}
              />
            </label>
            <label>
              hardware label
              <input data-help="Label displayed for this instrument."
                type="text"
                value={device.hardwareLabel || ''}
                onChange={(event) => setDeviceField('hardwareLabel', event.target.value)}
              />
            </label>
          </>
        )}
        {deviceKey === 'spectrometer' && (
          <label>
            NETIO power device
            <input data-help="Tango name of the power strip supplying this device."
              type="text"
              value={device.netioDevice || ''}
              onChange={(event) => setDeviceField('netioDevice', event.target.value)}
            />
          </label>
        )}
        {deviceKey === 'sampleStage' && (
          <label>
            positions, mm
            <textarea data-help="Define sample position shortcuts in millimetres."
              value={samplePositions.join('\n')}
              onChange={(event) => {
                const nextPositions = parseSamplePositionsText(event.target.value)
                  .map((value) => clamp(value, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM));
                if (nextPositions.length) {
                  onSamplePositionsChange(nextPositions);
                }
              }}
            />
          </label>
        )}
        <div className="pp-device-modal-actions">
          <button data-help="Include or exclude this device in the configuration."
            type="button" onClick={() => setDeviceField('enabled', !device.enabled)}>
            {device.enabled ? 'Disable' : 'Enable'}
          </button>
          {deviceKey === 'spectrometer' && (
            <button data-help="Change the configured power setting for the spectrometer."
              type="button" onClick={() => setDeviceField('powerOn', !device.powerOn)}>
              Power {device.powerOn ? 'off' : 'on'}
            </button>
          )}
          <button data-help="Configuration reload is unavailable in this dialog." type="button">Reload config</button>
          <button data-help="Server restart is unavailable here. Use the server dashboard to review its status." type="button">Restart Tango</button>
        </div>
      </section>
    </div>
  );
}

function DataBrowserWindow({
  open,
  embedded = false,
  sampleName,
  root,
  path,
  parent,
  entries,
  loading,
  error,
  selectedPath,
  topPath,
  onClose,
  onRefresh,
  onOpenPath,
  onSelectPath,
  onSetTopFolder,
  onLoadFile,
  onContinueFile,
  continueDisabled = false,
  onCreateFolder,
}) {
  if (!open) {
    return null;
  }

  return (
    <section className={`pp-data-window${embedded ? ' pp-data-window-embedded' : ''}`}
      role={embedded ? 'tabpanel' : undefined} id={embedded ? 'pp-view-files' : undefined}
      aria-labelledby={embedded ? 'pp-tab-files' : undefined}>
      <div className="pp-device-modal-title">
        <span>Data</span>
        <button data-help="Close the folder browser." type="button" onClick={onClose}>Close</button>
      </div>
      <div className="pp-data-paths">
        <div><span>root</span>{root || 'DATA_VD'}</div>
        <div><span>current</span>{path || root || 'DATA_VD'}</div>
        <div><span>top folder</span>{topPath || 'not selected'}</div>
        {selectedPath ? <div><span>selected</span>{selectedPath}</div> : null}
      </div>
      <div className="pp-data-actions">
        <button data-help="Return to the data root." type="button" onClick={() => onOpenPath(root)} disabled={!root || loading}>Root</button>
        <button data-help="Browse the parent folder." type="button" onClick={() => onOpenPath(parent)} disabled={!parent || loading}>Up</button>
        <button data-help="Read the folder contents again." type="button" onClick={onRefresh} disabled={loading}>Refresh</button>
        <button data-help="Use the displayed directory as the top of the file tree."
          type="button"
          onClick={() => onSetTopFolder(path || root)}
          disabled={!(path || root) || loading}
        >
          Set top folder
        </button>
        <button data-help="Create a directory for the entered sample name."
          type="button"
          onClick={() => onCreateFolder(sampleName)}
          disabled={!sampleName.trim() || loading}
        >
          New sample
        </button>
        {onContinueFile && <button data-help="Continue the selected interrupted H5 after checking the original scan settings."
          type="button" onClick={() => onContinueFile(selectedPath)}
          disabled={loading || continueDisabled || !entries.some(entry => entry.is_file
            && entry.path === selectedPath && /\.h(?:5|df5)(?:\.partial)?$/i.test(entry.name))}>
          Continue from H5
        </button>}
      </div>
      {error ? <div className="pp-hardware-error">{error}</div> : null}
      <div className="pp-data-list">
        {loading ? <div className="pp-data-empty">Loading...</div> : null}
        {!loading && entries.length === 0 ? <div className="pp-data-empty">Empty</div> : null}
        {!loading && entries.map((entry) => (
          <button data-help="Open the folder or select the file for inspection."
            type="button"
            key={entry.path}
            className={`pp-data-row ${entry.is_dir ? 'pp-data-row-dir' : ''}`}
            onDoubleClick={() => {
              if (entry.is_dir) {
                onOpenPath(entry.path);
              } else {
                onLoadFile(entry.path);
              }
            }}
            onClick={() => {
              onSelectPath(entry.path);
            }}
          >
            <strong>{entry.is_dir ? 'DIR' : 'FILE'}</strong>
            <span>{entry.name}</span>
            <small>{entry.is_file ? formatBytes(entry.size_bytes) : displayPathTail(entry.path)}</small>
          </button>
        ))}
      </div>
    </section>
  );
}

function HardwareModal({
  open,
  channels,
  devices,
  tangoServers,
  tangoStates,
  loading,
  tangoLoading,
  error,
  tangoError,
  onClose,
  onRefresh,
  onToggle,
  onBulkPower,
  onStartTango,
  onRestartTango,
}) {
  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const channelState = (channel) => {
    const output = devices[channel.device]?.outputs?.find((item) => item.id === channel.outputId);
    return output ? Number(output.state) === 1 : null;
  };

  return (
    <div className="pp-modal-backdrop" onClick={onClose}>
      <section className="pp-hardware-modal" onClick={(event) => event.stopPropagation()}>
        <div className="pp-device-modal-title">
          <span>Hardware</span>
          <button data-help="Close the hardware panel without switching outlets." type="button" onClick={onClose}>Close</button>
        </div>
        <div className="pp-hardware-content">
          <div className="pp-hardware-toolbar">
            <button data-help="Request power for the outputs required by the experiment."
              type="button" onClick={() => onBulkPower(true)} disabled={loading}>
              Turn all necessary ON
            </button>
            <button data-help="Request shutdown of the listed outputs. Check for other equipment using these supplies."
              type="button" onClick={() => onBulkPower(false)} disabled={loading}>
              Turn all OFF
            </button>
            <button data-help="Read the power and server states again." type="button" onClick={onRefresh} disabled={loading}>
              Refresh
            </button>
          </div>
          {error ? <div className="pp-hardware-error">{error}</div> : null}
          {tangoError ? <div className="pp-hardware-error">{tangoError}</div> : null}
          <div className="pp-hardware-columns">
          <div className="pp-hardware-column">
            <div className="pp-hardware-section-title">NETIO</div>
            <div className="pp-hardware-list">
              {channels.map((channel) => {
                const isOn = channelState(channel);
                return (
                  <button data-help="Toggle power to this physical outlet. Check which device is attached."
                    key={channel.key}
                    type="button"
                    className={`pp-hardware-toggle ${isOn ? 'pp-hardware-toggle-on' : ''}`}
                    onClick={() => onToggle(channel, !isOn)}
                    disabled={loading || isOn === null}
                  >
                    <span>{channel.label}</span>
                    <small>{channel.device} / out {channel.outputId}</small>
                    <strong>{isOn === null ? 'UNKNOWN' : (isOn ? 'ON' : 'OFF')}</strong>
                  </button>
                );
              })}
            </div>
          </div>
          <div className="pp-hardware-column">
            <div className="pp-hardware-section-title">Tango</div>
            <div className="pp-tango-list">
              {tangoServers.map((server) => {
                const status = server.device ? tangoStates[server.device] : { state: 'NOT CONFIGURED', ok: false };
                return (
                  <div key={server.key} className={`pp-tango-row ${status?.ok ? 'pp-tango-row-ok' : ''}`}>
                    <div>
                      <span>{server.label}</span>
                      <small>{server.device || server.note}</small>
                      {status?.error ? <em>{status.error}</em> : null}
                    </div>
                    <strong>{tangoLoading ? '...' : (status?.state || 'UNKNOWN')}</strong>
                    <button data-help="Request startup of this Tango server."
                      type="button"
                      onClick={() => onStartTango(server)}
                      disabled={!server.device || tangoLoading}
                    >
                      Start
                    </button>
                    <button data-help="Restart this Tango server, interrupting its devices."
                      type="button"
                      onClick={() => onRestartTango(server)}
                      disabled={!server.device || tangoLoading}
                    >
                      Restart
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
          </div>
        </div>
      </section>
    </div>
  );
}

function PlotlyChart({
  data,
  layout,
  config,
  className,
  onInteraction,
  onSelected,
  onPointerEnter,
  onPointerLeave,
}) {
  const nodeRef = useRef(null);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node) {
      return undefined;
    }
    Plotly.react(node, data, layout, config).catch(() => undefined);
    return undefined;
  }, [data, layout, config]);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node) {
      return undefined;
    }

    const resize = () => {
      Plotly.Plots.resize(node);
    };
    window.addEventListener('resize', resize);

    return () => {
      window.removeEventListener('resize', resize);
      try {
        Plotly.purge(node);
      } catch (_error) {
        // Ignore Plotly teardown races.
      }
    };
  }, []);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node || !node.on) {
      return undefined;
    }
    const interactionEvents = [
      'plotly_hover',
      'plotly_unhover',
      'plotly_selecting',
      'plotly_selected',
      'plotly_relayouting',
      'plotly_relayout',
    ];
    if (onInteraction) {
      interactionEvents.forEach((eventName) => node.on(eventName, onInteraction));
    }
    if (onSelected) {
      node.on('plotly_selected', onSelected);
    }
    return () => {
      if (node.removeListener) {
        if (onInteraction) {
          interactionEvents.forEach((eventName) => {
            node.removeListener(eventName, onInteraction);
          });
        }
        if (onSelected) {
          node.removeListener('plotly_selected', onSelected);
        }
      }
    };
  }, [onInteraction, onSelected]);

  return (
    <div
      ref={nodeRef}
      className={className}
      onMouseEnter={onPointerEnter}
      onMouseLeave={onPointerLeave}
    />
  );
}

export {
  PlotPanel, SampleStageControl, DeviceConfigModal, DataBrowserWindow, HardwareModal,
  PlotlyChart,
};
