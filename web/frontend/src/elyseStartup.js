import { readBankField } from './elyseLiveProjection';

// SuperVision Marche OK and Arrêt OK flags. These indicate software status.
export const startupStages = [
  ['GENERAL', 'modulator.general.start', 8, 11],
  ['FLUIDES', 'cooling.start', 2, 5],
  ['CHAUFFAGE', 'chauffage.start', 14, 17],
  ['PREMA', 'prema.start', 20, 23],
  ['FOCALES', 'focales.start', 32, 35],
  ['RELAIS HT', 'relays_ht.start', 26, 29],
];

export function startupSnapshot({payload, elapsed, failure}) {
  const unknown = {reason: 'Waiting for fresh, synchronized SuperVision telemetry.'};
  if (failure || payload?.server_state !== 'ON') return unknown;
  const banks = payload.snapshot?.publications;
  const {session_id: session, sequence} = banks?.EPS ?? {};
  const names = ['EPS','C3_IN_DIO96','C4_IN_DIO96'];
  if (!session || !Number.isSafeInteger(sequence) || sequence < 0 ||
      names.some(name => banks[name]?.session_id !== session || banks[name].sequence !== sequence)) return unknown;
  const bit = (bank, index) => {
    const sample = readBankField(payload, bank, index, 'boolean', elapsed, failure);
    return sample.quality === 'FRESH' ? sample.value : null;
  };
  const eps = index => bit('EPS', index);
  const inputs = index => bit('C4_IN_DIO96', index);
  const stages = startupStages.map(([, , on, off]) => [eps(on), eps(off)]);
  const returns = [0,6].map(index => bit('C3_IN_DIO96',index));
  const timer = inputs(18);
  const supplyOff = inputs(48);
  const ht = eps(45), pulses = eps(52);
  if ([...stages.flat(), ...returns, timer, supplyOff, ht, pulses].includes(null)) return unknown;
  const on = stages.map(([active]) => active);
  const next = on.indexOf(false);
  const snapshot = {session, sequence, on, returns, timer};
  if (stages.some(([active, stopped]) => active && stopped) || (next >= 0 && on.slice(next).some(Boolean))) {
    return {...snapshot, reason: 'Inconsistent stage flags. Check SuperVision.'};
  }
  if (!supplyOff || ht || pulses) return {...snapshot, reason: 'Check HT supply and modulator pulse status at the console.'};
  if (next === -1) return {...snapshot, reason: 'RELAIS HT reported on. Startup stops here.'};
  if (next >= 2 && returns.some(Boolean)) return {...snapshot, reason: 'Waiting for both 220 V returns to turn green.'};
  if (next === 5 && timer) return {...snapshot, reason: 'Waiting for Fin Tempo on the modulator.'};
  return {...snapshot, next};
}

export function checkStartupStep(previous, current, shutdown) {
  if (!['idle','completed','cancelled','failed','interrupted'].includes(shutdown?.status)) {
    throw new Error('Shutdown is running or its status is unavailable.');
  }
  if (previous.next == null || current.next !== previous.next || current.session !== previous.session ||
      !(current.sequence > previous.sequence)) {
    throw new Error('Telemetry stalled or conditions changed. Review SuperVision.');
  }
}
