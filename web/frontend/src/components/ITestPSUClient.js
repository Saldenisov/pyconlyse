// ITestPSUClient.js - Specialized client for iTest PSU devices
import React, { useState, useEffect, useRef, useCallback } from 'react';
import io from 'socket.io-client';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import './ITestPSUClient.css';
import './ITestMinimal.css';

const CURRENT_STEPS = [0.001, 0.01, 0.1, 1];
const DEFAULT_CURRENT_STEP = 0.1;

function readCurrentStep(storageKey) {
  try {
    const saved = Number(window.localStorage.getItem(storageKey));
    return CURRENT_STEPS.includes(saved) ? saved : DEFAULT_CURRENT_STEP;
  } catch {
    return DEFAULT_CURRENT_STEP;
  }
}

function readBeamLineOrder(storageKey) {
  if (!storageKey) return [];
  try {
    const saved = JSON.parse(window.localStorage.getItem(storageKey));
    return Array.isArray(saved) ? saved.filter(Number.isInteger) : [];
  } catch {
    return [];
  }
}

async function fetchItestTabConfig(deviceName) {
  const response = await fetch(`/api/device/ds_itest_psu/${deviceName}/tab_config`, {
    credentials: 'include'
  });

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}: ${response.statusText}`);
  }

  return response.json();
}

async function fetchItestSlotData(deviceName, qualified = false, signal) {
  const query = qualified ? '?qualified=1' : '';
  const response = await fetch(`/api/device/itest/${deviceName}/all_slots${query}`, {
    signal,
    credentials: 'include'
  });

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}: ${response.statusText}`);
  }

  return response.json();
}

function normalizeItestSlotData(data) {
  const ids = data.ids || [];
  const names = data.names || [];
  const states = data.states || [];
  const setpoints = Object.fromEntries(ids.map((id, index) => [id, data.currents_setpoint?.[index]]));
  const measuredCurrents = data.currents_meas || [];
  const limitsArray = data.current_limits || [];
  const limits = {};

  ids.forEach((id, idx) => {
    const min = limitsArray[idx * 2];
    const max = limitsArray[idx * 2 + 1];
    limits[id] = {
      min: min ?? -5.0,
      max: max ?? 15.0,
      verified: Number.isFinite(min) && Number.isFinite(max) && min <= max,
    };
  });

  return { ids, names, states, setpoints, measuredCurrents, limits };
}

function hasItestReadback(measuredCurrents, state) {
  const readyState = state?.split('.').pop();
  return (!readyState || ['ON', 'STANDBY', 'RUNNING', 'MOVING'].includes(readyState))
    && measuredCurrents.some(Number.isFinite);
}

function normalizeTabConfigs(rawConfigs) {
  const defaults = {
    V0: { slots: [], defaults: {}, enabled: true },
    VD2: { slots: [], defaults: {}, enabled: true },
    REF: { slots: [], defaults: {}, enabled: true },
    ALL: { slots: [], defaults: {}, enabled: true },
  };

  const aliases = {
    V0: 'V0',
    VD: 'V0',
    VD2: 'VD2',
    REF: 'REF',
    RF: 'REF',
    ALL: 'ALL',
  };

  const normalized = { ...defaults };
  Object.entries(rawConfigs || {}).forEach(([rawName, rawPayload]) => {
    const canonical = aliases[String(rawName).toUpperCase()];
    if (!canonical || !rawPayload) return;
    const slots = Array.isArray(rawPayload.slots)
      ? rawPayload.slots
          .map((value) => Number.parseInt(value, 10))
          .filter((value) => Number.isFinite(value))
      : [];
    const defaultsMap = {};
    Object.entries(rawPayload.defaults || {}).forEach(([slotId, value]) => {
      const key = Number.parseInt(slotId, 10);
      defaultsMap[Number.isFinite(key) ? key : slotId] = value;
    });

    normalized[canonical] = {
      ...defaults[canonical],
      ...rawPayload,
      slots,
      defaults: defaultsMap,
    };
  });

  return normalized;
}

function SlotCurrentControl({ name, setpoint, measured, limits, canStep, storageKey, onApply, readOnly, beamline, minimal }) {
  const [draft, setDraft] = useState(null);
  const [wheelEdit, setWheelEdit] = useState(null);
  const [saving, setSaving] = useState(false);
  const [currentStep, setCurrentStep] = useState(() => readCurrentStep(storageKey));
  const [stepMenuOpen, setStepMenuOpen] = useState(false);
  const requestActive = useRef(false);
  const editor = useRef(null);
  const currentInput = useRef(null);
  const stepButton = useRef(null);
  const inputValue = wheelEdit?.value.toFixed(3) ?? draft ?? (Number.isFinite(setpoint) ? setpoint.toFixed(3) : '');
  const wheelPending = Boolean(wheelEdit?.pending.length);
  const busy = saving || wheelPending;
  const following = minimal && wheelEdit !== null;

  useEffect(() => {
    const syncStep = (event) => {
      if (event.key === storageKey || event.key === null) {
        setCurrentStep(readCurrentStep(storageKey));
      }
    };
    window.addEventListener('storage', syncStep);
    return () => window.removeEventListener('storage', syncStep);
  }, [storageKey]);

  useEffect(() => {
    const input = currentInput.current;
    const adjustCurrent = (event) => {
      if (input.ownerDocument.activeElement !== input || input.readOnly || event.ctrlKey || !event.deltaY) return;
      event.preventDefault();
      if (!canStep) return;

      const increment = -Math.sign(event.deltaY) * currentStep;
      setWheelEdit((previous) => {
        const base = previous?.value ?? (draft?.trim() ? Number(draft) : setpoint);
        const target = Number((base + increment).toFixed(3));
        if (!Number.isFinite(target) || target < limits.min || target > limits.max) return previous;
        // The compact operator panel submits every wheel step, in order, even when
        // the supply is still confirming the previous step. Other clients coalesce.
        return { value: target, pending: minimal ? [...(previous?.pending ?? []), target] : [target] };
      });
    };
    // Override the browser's own number-input wheel step.
    input.addEventListener('wheel', adjustCurrent, { passive: false });
    return () => input.removeEventListener('wheel', adjustCurrent);
  }, [canStep, currentStep, draft, limits.min, limits.max, setpoint, minimal]);

  useEffect(() => {
    if (!stepMenuOpen) return undefined;
    editor.current?.querySelector('.itest-step-menu [aria-pressed="true"]')?.focus();
    const closeOutside = (event) => {
      if (!editor.current?.contains(event.target)) setStepMenuOpen(false);
    };
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, [stepMenuOpen]);

  const openStepMenu = (event) => {
    event.preventDefault();
    event.stopPropagation();
    setStepMenuOpen(true);
  };
  const chooseStep = (step) => {
    setCurrentStep(step);
    try {
      window.localStorage.setItem(storageKey, String(step));
    } catch {
      // The selected step is still available for this view.
    }
    setStepMenuOpen(false);
    (stepButton.current || currentInput.current)?.focus();
  };

  const apply = useCallback(async (value, fromWheel = false) => {
    if (readOnly || requestActive.current) return;
    requestActive.current = true;
    setSaving(true);
    try {
      const applied = await onApply(value);
      if (applied || fromWheel) setDraft(null);
      if (fromWheel) {
        const input = currentInput.current;
        const focused = input && input.ownerDocument.activeElement === input;
        setWheelEdit((latest) => {
          if (!applied || latest === null) return null;
          if (latest.pending[0] !== value) return latest;
          if (latest.pending.length > 1) return { ...latest, pending: latest.pending.slice(1) };
          // Keep the requested value while the power supply approaches it.
          return focused ? { value, pending: [] } : null;
        });
      } else if (applied) {
        setWheelEdit(null);
      }
    } finally {
      requestActive.current = false;
      setSaving(false);
    }
  }, [onApply, readOnly]);

  useEffect(() => {
    if (wheelEdit === null) return;
    if (readOnly || !canStep || wheelEdit.value < limits.min || wheelEdit.value > limits.max
      || wheelEdit.pending.some(value => value < limits.min || value > limits.max)) {
      setWheelEdit(null);
      return;
    }
    if (wheelEdit.pending.length && !saving) apply(wheelEdit.pending[0], true);
    if (minimal && !wheelEdit.pending.length && !saving && Number.isFinite(measured)
      && Math.abs(setpoint - wheelEdit.value) <= 0.0005
      && Math.abs(measured - setpoint) <= Math.min(0.01, currentStep / 2)) {
      // Resume following confirmed setpoints even if focus stays in this input.
      setWheelEdit(current => current === wheelEdit ? null : current);
    }
  }, [apply, canStep, limits.min, limits.max, readOnly, saving, wheelEdit, measured, setpoint, currentStep, minimal]);

  const nudge = (direction) => Number((setpoint + direction * currentStep).toFixed(3));

  return <>
    {minimal && <div className="itest-readout" data-following={following || undefined}>
      <output className="itest-measured" title="Measured current" aria-label={`${name} measured current`}>
        {Number.isFinite(measured) ? `${(Math.abs(measured) < 0.0005 ? 0 : measured).toFixed(3)} A` : '—'}
      </output>
      {following && <small>{wheelPending && Number.isFinite(setpoint)
        ? `Set ${setpoint.toFixed(3)}` : Number.isFinite(measured) ? 'Tracking' : 'No reading'}</small>}
    </div>}
    <div className="itest-current-editor" data-following={following || undefined} ref={editor} onKeyDown={(event) => {
      if (event.key === 'Escape' && stepMenuOpen) {
        event.stopPropagation();
        setStepMenuOpen(false);
        (stepButton.current || currentInput.current)?.focus();
      }
    }}>
      <div className="slot-control">
        <input
          ref={currentInput}
          type="number"
          step="0.001"
          min={limits.min}
          max={limits.max}
          value={inputValue}
          readOnly={readOnly || (saving && !wheelPending)}
          aria-label={beamline ? `${name} · consigne à régler (A)` : `${name} current (A)`}
          title={beamline ? `Molette : réglage direct par pas de ${currentStep} A` : `Mouse wheel: apply ${currentStep} A steps immediately` +
            (minimal ? ' · Right-click to change step' : '')}
          onContextMenu={minimal ? openStepMenu : undefined}
          className={minimal && inputValue.length > 6 ? 'current-input is-wide' : 'current-input'}
          onBlur={() => setWheelEdit((latest) => !minimal && latest?.pending.length ? latest : null)}
          onChange={(event) => {
            if (busy) return;
            setWheelEdit(null);
            setDraft(event.target.value);
          }}
          onKeyDown={(event) => {
            if (minimal && (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))) {
              openStepMenu(event);
              return;
            }
            if (event.key !== 'Enter' || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.stopPropagation();
            if (!event.repeat && !busy) apply(inputValue);
          }}
        />
        <div className="itest-current-arrows" onContextMenu={openStepMenu}>
          {[1, -1].map((direction) => {
            const target = nudge(direction);
            const action = direction === 1 ? 'Increase' : 'Decrease';
            const label = beamline
              ? `${direction === 1 ? 'Augmenter' : 'Diminuer'} la consigne · ${name}` : `${action} ${name} current`;
            return (
              <button key={direction} type="button"
                aria-label={label}
                title={beamline ? `${label} (${currentStep} A)` : `${action} by ${currentStep} A · right-click to change step`}
                disabled={readOnly || busy || !canStep || target < limits.min || target > limits.max}
                onClick={() => { setStepMenuOpen(false); apply(target); }}>
                {direction === 1 ? (beamline ? '>' : '▴') : (beamline ? '<' : '▾')}
              </button>
            );
          })}
        </div>
        {!minimal && <button data-help="Send the draft current to this channel."
          type="button" className="btn-set-current" disabled={busy || readOnly} onClick={() => apply(inputValue)}>
          {beamline ? 'Régler' : 'Set'}
        </button>}
      </div>
      <div className={minimal ? 'itest-menu-anchor' : 'slot-limits'}>
        {!minimal && <>
          <small>{beamline ? 'Limites' : 'Limits'}: {limits.verified || !beamline ? `${limits.min}…${limits.max} A` : '—'}</small>
          <button data-help="Choose the increment for wheel and arrow changes." ref={stepButton} type="button" className="itest-step-trigger"
            aria-label={beamline ? `${name} · pas : ${currentStep} A` : `${name} current step: ${currentStep} A`}
            aria-expanded={stepMenuOpen} onClick={() => setStepMenuOpen(!stepMenuOpen)}>
            {beamline ? 'Pas' : 'Step'} {currentStep} A
          </button>
        </>}
        {stepMenuOpen && (
          <div className="itest-step-menu" role="group" aria-label={`${name} current step options`}>
            {CURRENT_STEPS.map((step) => (
              <button data-help="Use this current increment for subsequent adjustments."
                type="button" key={step} aria-pressed={step === currentStep} onClick={() => chooseStep(step)}>
                {step} A
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  </>;
}

const canonicalSlotName = (name) => String(name || '').toLowerCase().replace(/[^a-z0-9]/g, '');

const ITestPSUClient = ({ deviceName, fixedTab = null, compact = false, readOnly = false, beamline = false,
  extraSlotNames = {}, onSetpointsChange, vd2Actions, alignmentTitle, showAllSlots = false, minimal = false }) => {
  // Tab configuration
  const [selectedTab, setActiveTab] = useState('V0');
  const activeTab = fixedTab || selectedTab;
  const [tabConfigs, setTabConfigs] = useState({
    V0: { slots: [], defaults: {}, enabled: true },
    VD2: { slots: [], defaults: {}, enabled: true },
    REF: { slots: [], defaults: {}, enabled: true },
    ALL: { slots: [], defaults: {}, enabled: true }
  });
  
  // Slot data arrays
  const [slotNames, setSlotNames] = useState([]);
  const [configuredNames, setConfiguredNames] = useState({});
  const [hardwareAvailable, setHardwareAvailable] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [reconnectError, setReconnectError] = useState('');
  const commandsLocked = readOnly || reconnecting || !hardwareAvailable;
  const [slotIds, setSlotIds] = useState([]);
  const [slotStates, setSlotStates] = useState([]);
  const [slotSetpoints, setSlotSetpoints] = useState({});
  const [slotMeasuredCurrents, setSlotMeasuredCurrents] = useState([]);
  const [slotLimits, setSlotLimits] = useState({}); // slot_id -> {min, max}
  
  const [monitoring, setMonitoring] = useState(false);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const orderKey = beamline ? `pyconlyse.itest.beamline-order.${deviceName.toLowerCase()}.${activeTab}` : null;
  const [slotOrder, setSlotOrder] = useState(() => readBeamLineOrder(orderKey));
  const dragging = useRef(null);
  const [dropTarget, setDropTarget] = useState(null);
  
  const socketRef = useRef(null);
  const reconnectActive = useRef(false);

  const applySlotData = useCallback((data) => {
    const { ids, names, states, setpoints, measuredCurrents, limits } = normalizeItestSlotData(data);
    const available = data.hardware_available !== false && hasItestReadback(measuredCurrents, data.hardware_state);
    setHardwareAvailable(available);
    setSlotIds(ids);
    setSlotNames(names);
    setSlotStates(states);
    setSlotSetpoints(setpoints);
    setSlotMeasuredCurrents(measuredCurrents);
    setSlotLimits(limits);
    return available;
  }, []);

  useEffect(() => {
    if (!onSetpointsChange) return;
    const available = hardwareAvailable && !reconnecting;
    onSetpointsChange(available ? Object.fromEntries(slotIds.flatMap((id, index) =>
      Number.isFinite(slotSetpoints[id]) && slotNames[index] ? [[slotNames[index], slotSetpoints[id]]] : [])) : {});
  }, [hardwareAvailable, reconnecting, onSetpointsChange, slotIds, slotNames, slotSetpoints]);

  useEffect(() => {
    if (!beamline || !deviceName) return undefined;
    const controller = new AbortController();
    let timer;
    const loadConfig = async () => {
      try {
        const config = await fetchItestTabConfig(deviceName);
        if (controller.signal.aborted) return;
        setTabConfigs(normalizeTabConfigs(config.tab_configs));
        setConfiguredNames(config.slot_names || {});
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    const readSlots = async () => {
      try {
        const data = await fetchItestSlotData(deviceName, true, controller.signal);
        if (!controller.signal.aborted) applySlotData(data);
      } catch {
        if (!controller.signal.aborted) setHardwareAvailable(false);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(readSlots, 1000);
      }
    };
    loadConfig();
    readSlots();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [deviceName, beamline, applySlotData]);

  useEffect(() => {
    if (beamline) return undefined;
    let disposed = false;

    const loadInitialData = async () => {
      if (!deviceName) {
        setLoading(false);
        return;
      }

      try {
        setLoading(true);
        const [configData, slotData] = await Promise.all([
          fetchItestTabConfig(deviceName),
          fetchItestSlotData(deviceName),
        ]);

        if (disposed) {
          return;
        }

        setTabConfigs((current) => normalizeTabConfigs(configData.tab_configs || current));
        applySlotData(slotData);
        setError(null);
      } catch (err) {
        if (!disposed) {
          setHardwareAvailable(false);
          setError(err.message);
        }
      } finally {
        if (!disposed) {
          setLoading(false);
        }
      }
    };

    loadInitialData();

    if (socketRef.current) {
      socketRef.current.disconnect();
      socketRef.current = null;
    }

    if (deviceName) {
      const socket = io('/', {
        withCredentials: true,
      });
      socketRef.current = socket;

      socket.on('connect', () => {
        if (disposed || socketRef.current !== socket) return;
        socket.emit('subscribe_device', { device: deviceName });
      });

      socket.on('subscribed', (data) => {
        if (disposed || socketRef.current !== socket || data.device !== deviceName) return;
        setMonitoring(true);
      });

      socket.on('disconnect', () => {
        if (disposed || socketRef.current !== socket) return;
        setMonitoring(false);
        setHardwareAvailable(false);
      });

      socket.on('connect_error', (err) => {
        if (disposed || socketRef.current !== socket) return;
        setMonitoring(false);
        setHardwareAvailable(false);
        setError(err.message);
      });

      socket.on('device_update', (data) => {
        if (disposed || socketRef.current !== socket || data.device !== deviceName || !Array.isArray(data.slots)) {
          return;
        }

        setMonitoring(true);
        setError(null);
        setSlotIds(data.slots.map((slot) => slot.id));
        setSlotNames(data.slots.map((slot) => slot.name));
        setSlotStates(data.slots.map((slot) => (slot.state ? 1 : 0)));
        setSlotSetpoints(Object.fromEntries(data.slots.map((slot) => [slot.id, slot.current_setpoint])));
        const measuredCurrents = data.slots.map((slot) => slot.current_measured);
        setSlotMeasuredCurrents(measuredCurrents);
        setHardwareAvailable(hasItestReadback(measuredCurrents, data.state));
      });

      socket.on('device_error', (data) => {
        if (!disposed && socketRef.current === socket && data.device === deviceName) {
          setHardwareAvailable(false);
          setError(data.error);
        }
      });
    } else {
      setMonitoring(false);
    }

    return () => {
      disposed = true;
      if (socketRef.current) {
        socketRef.current.disconnect();
        socketRef.current = null;
      }
    };
  }, [deviceName, beamline, applySlotData]);

  const fetchSlotData = async () => {
    try {
      setLoading(true);
      const data = await fetchItestSlotData(deviceName);
      applySlotData(data);
      setError(null);
    } catch (err) {
      setHardwareAvailable(false);
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const reconnect = async () => {
    if (readOnly || reconnectActive.current) return;
    reconnectActive.current = true;
    setReconnecting(true);
    setReconnectError('');
    try {
      const response = await fetchWithHardwareApproval(`/api/device/${deviceName}/command/reload_connection`, {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ args: null }),
      });
      const result = await response.json();
      if (!response.ok || result?.success !== true) throw new Error(result?.error || 'iTest reconnect failed');
      if (!applySlotData(await fetchItestSlotData(deviceName, true))) {
        throw new Error('iTest reconnect returned no valid current readback');
      }
      setError(null);
    } catch (err) {
      setReconnectError(err.message);
    } finally {
      reconnectActive.current = false;
      setReconnecting(false);
    }
  };

  const loadTabDefaults = async (tabName) => {
    const config = tabConfigs[tabName];
    if (!config || !config.defaults) return;
    
    try {
      for (const [slotId, defaultValue] of Object.entries(config.defaults)) {
        await setSlotCurrent(parseInt(slotId), defaultValue);
      }
      setError(null);
    } catch (err) {
      setError(`Failed to load defaults: ${err.message}`);
    }
  };
  
  const toggleTabOutputs = async (tabName, state) => {
    const config = tabConfigs[tabName];
    if (!config || !config.slots) return;
    
    try {
      for (const slotId of config.slots) {
        await setSlotOutputState(slotId, state ? 1 : 0);
      }
      setError(null);
    } catch (err) {
      setError(`Failed to toggle outputs: ${err.message}`);
    }
  };

  const setSlotOutputState = async (slotId, state) => {
    if (commandsLocked) return;
    try {
      const url = `/api/device/itest/${deviceName}/slot/${slotId}/output`;
      const response = await fetchWithHardwareApproval(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ state })
      });
      
      if (response.ok) {
        if (!beamline) await fetchSlotData();
      } else {
        throw new Error(`Failed to set output state`);
      }
    } catch (err) {
      setError(err.message);
    }
  };

  const setSlotCurrent = async (slotId, inputValue) => {
    if (commandsLocked) throw new Error('iTest controls are locked');
    const limits = slotLimits[slotId] || { min: -5.0, max: 15.0 };
    const value = typeof inputValue === 'string' && inputValue.trim() ? Number(inputValue) : inputValue;
    if (!Number.isFinite(value)) throw new Error('Please enter a valid number');
    if (value < limits.min || value > limits.max) {
      throw new Error(`Current ${value}A outside limits [${limits.min}, ${limits.max}]A`);
    }

    const socket = socketRef.current;
    const url = `/api/device/itest/${deviceName}/slot/${slotId}/current`;
    const response = await fetchWithHardwareApproval(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ value })
    });
    const data = await response.json();
    if (!response.ok || data?.success !== true) {
      throw new Error(data?.error || 'Failed to set current');
    }
    if (data.slot_id !== slotId || !Number.isFinite(data.current_setpoint)) {
      throw new Error('iTest did not return a valid setpoint for this channel');
    }
    if (socketRef.current === socket) {
      setSlotSetpoints((previous) => ({ ...previous, [slotId]: data.current_setpoint }));
    }
    if (minimal && Math.abs(data.current_setpoint - value) > 0.0005) {
      throw new Error('iTest did not confirm the requested setpoint. Check the current before continuing.');
    }
  };
  
  const handleSlotCurrentChange = async (slotId, inputValue) => {
    const socket = socketRef.current;
    try {
      await setSlotCurrent(slotId, inputValue);
      if (socketRef.current === socket) setError(null);
      return true;
    } catch (err) {
      if (socketRef.current === socket) setError(err.message);
      return false;
    }
  };

  if (loading) {
    return <div className="itest-client loading">Loading iTest PSU...</div>;
  }

  const currentTabConfig = tabConfigs[activeTab] || { slots: [], defaults: {}, enabled: true };
  const primarySlots = [...currentTabConfig.slots, ...slotIds.filter((_id, index) =>
    Object.hasOwn(extraSlotNames, canonicalSlotName(slotNames[index])))];
  const otherTab = activeTab === 'VD2' ? 'V0' : activeTab === 'V0' ? 'VD2' : null;
  const requestedSlots = [...new Set(showAllSlots
    ? (otherTab ? [...primarySlots, ...tabConfigs[otherTab].slots, ...slotIds] : slotIds)
    : primarySlots)];
  const orderedSlots = beamline ? [...new Set([...slotOrder, ...requestedSlots])] : requestedSlots;
  const currentSlots = orderedSlots.filter(id => requestedSlots.includes(id) && (beamline || slotIds.includes(id)));
  const moveSlot = (source, target) => {
    const from = orderedSlots.indexOf(source);
    const to = orderedSlots.indexOf(target);
    if (from < 0 || to < 0 || from === to) return;
    const next = [...orderedSlots];
    next.splice(from, 1);
    next.splice(to, 0, source);
    setSlotOrder(next);
    try { window.localStorage.setItem(orderKey, JSON.stringify(next)); } catch { /* applied in memory */ }
  };
  const endDrag = () => {
    dragging.current = null;
    setDropTarget(null);
  };
  const allCurrentSlotsEnabled =
    currentSlots.length > 0 &&
    currentSlots.every((id) => {
      const idx = slotIds.indexOf(id);
      return idx >= 0 && slotStates[idx] === 1;
    });

  return (
    <div className={`itest-client${compact ? ' is-compact' : ''}${beamline ? ' itest-beamline' : ''}${minimal ? ' is-minimal' : ''}`}>
      <div className={alignmentTitle ? "vd2-magnet-header" : "client-header"}>
        {(vd2Actions || alignmentTitle) ? <h2 className={`itest-connection-name ${hardwareAvailable ? 'is-connected' : 'is-disconnected'}`}
          role="status" aria-label={hardwareAvailable ? 'iTest PSU connected' : 'iTest PSU disconnected'}
          title={hardwareAvailable ? `${deviceName} · Connected` : `${deviceName} · Readback unavailable`}>{alignmentTitle || 'iTest PSU'}</h2>
          : <h2>{beamline ? `iTest · ${activeTab}` : `iTest PSU: ${deviceName}`}</h2>}
        <div className="connection-status">
          {!vd2Actions && !alignmentTitle && (beamline ? <span role="status">
            {hardwareAvailable ? 'Télémétrie iTest active' : 'Télémétrie iTest indisponible'}
          </span> : <>
            <span className={`status ${hardwareAvailable ? 'connected' : 'disconnected'}`}>
              {hardwareAvailable ? 'iTest connected' : 'iTest readback unavailable'}
            </span>
            <span className={`monitor-btn ${monitoring ? 'active' : ''}`} role="status" aria-live="polite">
              {monitoring ? 'Monitoring automatically' : 'Waiting for monitoring'}
            </span>
          </>)}
          {vd2Actions && <button type="button" className="itest-reconnect" disabled={commandsLocked || !vd2Actions.canZero}
            title="Zero all iTest and ELYSE magnets" onClick={vd2Actions.zeroAll}>Zero</button>}
          <button type="button" className="itest-reconnect" disabled={readOnly || reconnecting}
            aria-label={reconnecting ? 'Reconnecting iTest…' : 'Reconnect iTest'}
            title={reconnecting ? 'Reconnecting iTest…' : 'Reconnect iTest'} onClick={reconnect}>
            {(vd2Actions || alignmentTitle) ? <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M20 5v6h-6M4 19v-6h6M5 8a8 8 0 0 1 15 3M19 16a8 8 0 0 1-15-3" />
            </svg> : reconnecting ? 'Reconnecting iTest…' : 'Reconnect iTest'}
          </button>
        </div>
      </div>

      {/* Tab navigation */}
      {!fixedTab && <div className="tab-navigation">
        {Object.keys(tabConfigs).map(tabName => (
          <button data-help="Display the supply channels for this group."
            key={tabName}
            className={`tab-btn ${activeTab === tabName ? 'active' : ''}`}
            onClick={() => setActiveTab(tabName)}
          >
            {tabName}
          </button>
        ))}
      </div>}

      {/* Tab controls */}
      {!compact && <div className="tab-controls">
        <button data-help="Send the saved default currents to the channels in this group."
          className="btn-load-defaults" disabled={commandsLocked}
          onClick={() => loadTabDefaults(activeTab)}
        >
          Load Defaults
        </button>
        <label className="toggle-all">
          <input data-help="Switch all outputs in this group together."
            type="checkbox"
            checked={allCurrentSlotsEnabled} disabled={commandsLocked}
            onChange={(e) => toggleTabOutputs(activeTab, e.target.checked)}
          />
          <span>Enable All Slots</span>
        </label>
      </div>}

      {error && (
        <div className="error-alert">
          <strong>Error:</strong> {error}
          {!beamline && <button data-help="Read the current supply channel states again." onClick={fetchSlotData}>Retry</button>}
        </div>
      )}
      {reconnectError && <div className="error-alert" role="alert">{reconnectError}</div>}

      {compact && !beamline && fixedTab && (minimal || (!vd2Actions && hardwareAvailable)) &&
        <div className="itest-slot-summary" role="status">
          {minimal ? <div className="itest-headings magnet-columns"><span>Name</span>
            <span>Measured</span><span>Target</span></div>
            : <>{showAllSlots ? 'All iTest channels' : 'iTest channels'} · {currentSlots.length}/{slotIds.length}</>}
        </div>}
      {/* Slot controls grid */}
      <div className={beamline ? 'sup-line__grid itest-beamline__grid' : 'slots-grid'}>
        {currentSlots.map(slotId => {
          const idx = slotIds.indexOf(slotId);
          const hasReading = hardwareAvailable && idx >= 0;
          const nativeName = (beamline && configuredNames[slotId]) || slotNames[idx];
          const name = extraSlotNames[canonicalSlotName(nativeName)] || nativeName || `Slot ${slotId}`;
          const state = hasReading ? slotStates[idx] : undefined;
          const setpoint = hasReading ? slotSetpoints[slotId] : null;
          const measured = hasReading ? slotMeasuredCurrents[idx] : null;
          const limits = (hasReading && slotLimits[slotId]) || { min: -5.0, max: 15.0 };
          const editor = <SlotCurrentControl key={`${deviceName}:${slotId}`} name={name} setpoint={setpoint} measured={measured} limits={limits}
            readOnly={commandsLocked || (beamline && !limits.verified)} beamline={beamline} minimal={minimal}
            canStep={Number.isFinite(slotSetpoints[slotId]) && slotLimits[slotId]?.verified}
            storageKey={`pyconlyse.itest.current-step.${deviceName.toLowerCase()}.${slotId}`}
            onApply={(value) => handleSlotCurrentChange(slotId, value)} />;
          if (beamline) {
            const outputKnown = state === 0 || state === 1;
            return <section key={slotId} aria-label={name} data-slot-id={slotId}
              className={`sup-line__card itest-beamline__card${dropTarget === slotId ? ' is-drop-target' : ''}`}
              onDragOver={(event) => {
                if (dragging.current === null || dragging.current === slotId) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = 'move';
                setDropTarget(slotId);
              }}
              onDrop={(event) => {
                if (dragging.current === null) return;
                event.preventDefault();
                moveSlot(dragging.current, slotId);
                endDrag();
              }}>
              <div className="sup-line__toolbar">
                <button data-help="Switch this magnet output on or off. Check its measured current."
                  type="button" aria-label={`${name} · marche / arrêt`} aria-pressed={outputKnown ? state === 1 : undefined}
                  disabled={commandsLocked || !outputKnown} onClick={() => setSlotOutputState(slotId, state === 1 ? 0 : 1)}>M/A</button>
                <div className="sup-line__states">
                  <span className={state === 1 ? 'itest-beamline__output-on' : ''} role="img"
                    aria-label={outputKnown ? state === 1 ? 'Sortie en marche' : 'Sortie à l’arrêt' : 'Sortie inconnue'} />
                </div>
                <button type="button" className="itest-beamline__handle" draggable aria-label={`Déplacer ${name}`}
                  title="Glisser ou utiliser les touches fléchées"
                  onDragStart={(event) => {
                    dragging.current = slotId;
                    event.dataTransfer.setData('text/plain', String(slotId));
                    event.dataTransfer.effectAllowed = 'move';
                  }} onDragEnd={endDrag}
                  onKeyDown={(event) => {
                    const offsets = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -4, ArrowDown: 4 };
                    if (!(event.key in offsets)) return;
                    event.preventDefault();
                    const target = currentSlots[currentSlots.indexOf(slotId) + offsets[event.key]];
                    if (target !== undefined) moveSlot(slotId, target);
                  }}>⠿</button>
              </div>
              <div className="sup-line__range">Slot {slotId}</div>
              <h3 title={name}>{name}</h3>
              <div className="sup-line__readings">
                {[[setpoint, 'Consigne', 'consigne'], [measured, 'Lecture', 'lecture']].map(([value, label, field]) => (
                  <div key={field} className={`sup-line__value sup-line__value--${field}`}>
                    <small>{label}</small>
                    <output aria-label={`${name} · ${label}`}>{Number.isFinite(value) ? value.toFixed(3) : '—'}</output>
                    <span>A</span>
                  </div>
                ))}
              </div>
              {editor}
            </section>;
          }
          
          return (
            <div key={slotId} className="slot-card">
              <div className="slot-header">
                <h4 title={minimal ? `Slot ${slotId}` : undefined}>{name}</h4>
                {showAllSlots && !minimal && <span className="itest-slot-id">Slot {slotId}</span>}
                <label className="toggle-switch">
                  <input data-help="Enable or disable the output for this channel."
                    type="checkbox"
                    checked={state === 1} disabled={commandsLocked} aria-label={`${name} output`}
                    onChange={(e) => setSlotOutputState(slotId, e.target.checked ? 1 : 0)}
                  />
                  <span className="toggle-slider"></span>
                </label>
              </div>
              
              {!minimal && <div className="slot-readings">
                <div className="reading">
                  <span className="label">Setpoint:</span>
                  <span className="value">{Number.isFinite(setpoint) ? `${setpoint.toFixed(3)} A` : '—'}</span>
                </div>
                <div className="reading">
                  <span className="label">Measured:</span>
                  <span className="value">{Number.isFinite(measured) ? `${measured.toFixed(3)} A` : '—'}</span>
                </div>
              </div>}

              {editor}
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default ITestPSUClient;
