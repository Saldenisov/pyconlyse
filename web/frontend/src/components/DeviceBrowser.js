// DeviceBrowser.js - Device browser and selector component
import React, { useState, useEffect } from 'react';
import DeviceControl from './DeviceControl';
import ITestPSUClient from './ITestPSUClient';
import CameraClient from './CameraClient';
import DSNetioPDUClient from './DSNetioPDUClient';
import DSStandaMotorsClient from './DSStandaMotorsClient';
import LaserPointingController from './LaserPointingController';
import { resolveDeviceFamily } from '../utils/deviceFamily';
import './DeviceBrowser.css';

const DeviceBrowser = () => {
  const [devices, setDevices] = useState([]);
  const [selectedDevice, setSelectedDevice] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState('');
  const [clientType, setClientType] = useState('generic');

  useEffect(() => {
    fetchDevices();
  }, []);

  const fetchDevices = async () => {
    try {
      setLoading(true);
      const response = await fetch('/api/devices?probe_state=0&include_dserver=0', {
        credentials: 'include'
      });
      
      if (response.ok) {
        const data = await response.json();
        setDevices(data.devices || []);
        setError(null);
      } else {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }
    } catch (err) {
      console.error('Error fetching devices:', err);
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const getDeviceType = (deviceName, deviceClass = '') => {
    return resolveDeviceFamily(deviceName, deviceClass);
  };

  const getDeviceIcon = (deviceType, state) => {
    const stateColor = state === 'ON' ? '🟢' : state === 'FAULT' ? '🔴' : '🟡';
    
    switch (deviceType) {
      case 'itest_psu':
        return `⚡ ${stateColor}`;
      case 'netio':
        return `🔌 ${stateColor}`;
      case 'camera':
        return `📷 ${stateColor}`;
      case 'motor':
        return `⚙️ ${stateColor}`;
      case 'laser_pointing':
        return `🎯 ${stateColor}`;
      default:
        return `🔧 ${stateColor}`;
    }
  };

  const selectDevice = (device) => {
    setSelectedDevice(device);
    const deviceType = getDeviceType(device.name, device.class);
    setClientType(deviceType === 'generic' ? 'generic' : deviceType);
  };

  const filteredDevices = devices.filter(device => 
    device.name.toLowerCase().includes(filter.toLowerCase()) ||
    (device.class && device.class.toLowerCase().includes(filter.toLowerCase())) ||
    (device.server && device.server.toLowerCase().includes(filter.toLowerCase()))
  );

  const availableDevices = filteredDevices.filter(device => device.available);
  const unavailableDevices = filteredDevices.filter(device => !device.available);

  const renderClient = () => {
    if (!selectedDevice) return null;

    switch (clientType) {
      case 'itest_psu':
        return <ITestPSUClient deviceName={selectedDevice.name} />;
      case 'camera':
        return <CameraClient initialCamera={selectedDevice.name} />;
      case 'netio':
        return <DSNetioPDUClient deviceNames={[selectedDevice.name]} />;
      case 'motor':
        return <DSStandaMotorsClient defaultConfig="test" motorOverride={[selectedDevice.name]} />;
      case 'laser_pointing':
        return <LaserPointingController deviceName={selectedDevice.name} />;
      default:
        return <DeviceControl deviceName={selectedDevice.name} deviceType={clientType} />;
    }
  };

  const clientOptions = (() => {
    const selectedType = selectedDevice
      ? getDeviceType(selectedDevice.name, selectedDevice.class)
      : 'generic';

    if (selectedType === 'itest_psu') {
      return [
        { value: 'itest_psu', label: 'iTest PSU' },
        { value: 'generic', label: 'Generic Control' },
      ];
    }

    if (selectedType === 'camera') {
      return [
        { value: 'camera', label: 'Camera Client' },
        { value: 'generic', label: 'Generic Control' },
      ];
    }

    if (selectedType === 'motor') {
      return [
        { value: 'motor', label: 'Motor Client' },
        { value: 'generic', label: 'Generic Control' },
      ];
    }

    if (selectedType === 'laser_pointing') {
      return [
        { value: 'laser_pointing', label: 'Laser Pointing Controller' },
        { value: 'generic', label: 'Generic Control' },
      ];
    }

    if (selectedType === 'netio') {
      return [
        { value: 'netio', label: 'NETIO PDU' },
        { value: 'generic', label: 'Generic Control' },
      ];
    }

    return [{ value: 'generic', label: 'Generic Control' }];
  })();

  if (loading) {
    return (
      <div className="device-browser">
        <div className="loading">Loading devices...</div>
      </div>
    );
  }

  return (
    <div className="device-browser">
      <div className="browser-sidebar">
        <div className="sidebar-header">
          <h2>Device Browser</h2>
          <button data-help="Read the current list of Tango devices." onClick={fetchDevices} className="refresh-btn">🔄 Refresh</button>
        </div>

        <div className="filter-section">
          <input data-help="Narrow the device tree to matching names."
            type="text"
            placeholder="Filter devices..."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="filter-input"
          />
        </div>

        {error && (
          <div className="error-section">
            <div className="error">Error: {error}</div>
            <button data-help="Request the device list again." onClick={fetchDevices}>Retry</button>
          </div>
        )}

        <div className="devices-section">
          <div className="section-header">
            <h3>Available Devices ({availableDevices.length})</h3>
          </div>
          
          <div className="device-list">
            {availableDevices.map(device => {
              const deviceType = getDeviceType(device.name, device.class);
              const isSelected = selectedDevice && selectedDevice.name === device.name;
              
              return (
                <div
                  key={device.name}
                  className={`device-item ${isSelected ? 'selected' : ''}`}
                  data-help="Select this Tango device to inspect its status, attributes and available commands."
                  onClick={() => selectDevice(device)}
                >
                  <div className="device-icon">
                    {getDeviceIcon(deviceType, device.state)}
                  </div>
                  <div className="device-info">
                    <div className="device-name">{device.name}</div>
                    <div className="device-details">
                      <span className="device-class">{device.class}</span>
                      <span className="device-state">{device.state}</span>
                    </div>
                    <div className="device-server">{device.server}</div>
                  </div>
                </div>
              );
            })}
          </div>

          {unavailableDevices.length > 0 && (
            <>
              <div className="section-header">
                <h3>Unavailable Devices ({unavailableDevices.length})</h3>
              </div>
              
              <div className="device-list unavailable">
                {unavailableDevices.map(device => (
                  <div key={device.name} className="device-item unavailable">
                    <div className="device-icon">🔴</div>
                    <div className="device-info">
                      <div className="device-name">{device.name}</div>
                      <div className="device-details">Unavailable</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>

        {selectedDevice && (
          <div className="client-type-section">
            <h4>Client Type</h4>
            <select data-help="Choose which client to use for this device."
              value={clientType} 
              onChange={(e) => setClientType(e.target.value)}
              className="client-type-select"
            >
              {clientOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="client-area">
        {selectedDevice ? (
          <>
            <div className="client-header">
              <h2>Device Client</h2>
              <div className="selected-device">
                {getDeviceIcon(getDeviceType(selectedDevice.name, selectedDevice.class), selectedDevice.state)}
                <span>{selectedDevice.name}</span>
              </div>
            </div>
            {renderClient()}
          </>
        ) : (
          <div className="no-selection">
            <div className="placeholder">
              <h3>Select a device to control</h3>
              <p>Choose a device from the browser on the left to start controlling it through the web interface.</p>
              <div className="features">
                <h4>Available Features:</h4>
                <ul>
                  <li>📊 Real-time monitoring</li>
                  <li>⚡ Direct device control</li>
                  <li>📝 Attribute reading/writing</li>
                  <li>🎛️ Command execution</li>
                  <li>🔌 WebSocket live updates</li>
                </ul>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export default DeviceBrowser;
