import HelpLink from './operator-help/HelpLink';
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import './AcquisitionCommands.css';
import { CIRCULATION_CONFIRMATION, validCommandValue, sameCommandValue, describeCommandValue } from './acquisitionCommandValue';
import { historicalCommandKey, useHistoryAcknowledgments } from './historicalNotices';

const Context = createContext(null);
const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (x) => x.toString(16).padStart(2, '0')).join('');
const changedMessage = 'État Acquisition modifié ou périmé. Relire et confirmer à nouveau.';
const capabilityKey = (value) => JSON.stringify(Object.keys(value?.capabilities || {}).sort()
  .map((name) => [name, value.capabilities[name]?.enabled, value.capabilities[name]?.reason || '']));
const currentNative = (value) => value?.source_selected === true
  && (value.source_mode === undefined || ['PYTHON_NATIVE', 'LABVIEW_VI'].includes(value.source_mode))
  && /^[0-9a-f]{32}$/.test(value.session_id || '') && Number.isSafeInteger(value.revision) && value.revision >= 0;
const validValue = validCommandValue;
const hasCommandAccess = (view) => view?.source_mode !== 'LABVIEW_VI'
  || view.supervision_access?.unlocked === true;
const validForView = (view, operation, value) => {
  if (view?.source_mode !== 'LABVIEW_VI') return validValue(operation, value);
  const capability = view.capabilities?.[operation];
  if (!capability || !capability.takes_value) return value === null;
  if (capability.value_kind === 'boolean') return typeof value === 'boolean';
  if (capability.value_kind === 'integer') return Number.isSafeInteger(value);
  if (capability.value_kind === 'number') return typeof value === 'number' && Number.isFinite(value);
  return typeof value === 'string' && value.length <= 512;
};
export function circulationConfirmationCandidates(view) {
  const safety = view?.cooling_safety;
  const candidates = safety?.confirmation_candidates;
  if (safety?.confirmation_required !== true || !Array.isArray(candidates)
    || !validValue(CIRCULATION_CONFIRMATION, { incident_ids: candidates.map((item) => item?.incident_id) })
    || candidates.some((item) => !['CANON', 'SECTION'].includes(item?.circuit)
      || typeof item.deadline_utc !== 'string' || !Number.isFinite(Date.parse(item.deadline_utc)))) return [];
  return candidates.map(({ incident_id, circuit, deadline_utc }) => ({ incident_id, circuit, deadline_utc }));
}
const waterKey = (view) => JSON.stringify(circulationConfirmationCandidates(view));
const waterSelectionCurrent = (view, value) => sameCommandValue(CIRCULATION_CONFIRMATION, value,
  { incident_ids: circulationConfirmationCandidates(view).map((item) => item.incident_id) });
const deadlineText = (value) => new Date(value).toLocaleTimeString('fr-FR', {
  timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
export const COMMAND_INTENTS_KEY = 'elyse-acquisition-unresolved-intents-v1';
const TERMINAL = new Set(['COMPLETED', 'FAILED', 'REJECTED', 'INTERRUPTED', 'DISPATCHED']);
const ROUTINE_OUTCOMES = new Set(['COMPLETED', 'DISPATCHED', 'QUEUED', 'EXECUTING']);
const needsAttention = (receipt) => Boolean(receipt.error) || !ROUTINE_OUTCOMES.has(receipt.outcome);
const emptyLedger = () => ({ schema_version: 1, intents: [], stop_intent: null, error: '' });
const validIntent = (item) => /^[0-9a-f]{32}$/.test(item?.command_id || '')
  && /^[0-9a-f]{32}$/.test(item?.session_id || '') && typeof item.operation === 'string'
  && Number.isSafeInteger(item.expected_revision) && item.expected_revision >= 0
  && (validValue(item.operation, item.value) || item.vi_value === true
    && (typeof item.value === 'boolean' || typeof item.value === 'number' && Number.isFinite(item.value)
      || typeof item.value === 'string' && item.value.length <= 512));
function readLedger() {
  try {
    const raw = window.sessionStorage.getItem(COMMAND_INTENTS_KEY);
    if (raw === null) return emptyLedger();
    const value = JSON.parse(raw);
    if (value?.schema_version !== 1 || !Array.isArray(value.intents) || value.intents.length > 16
      || typeof value.error !== 'string' || value.intents.some((item) => !validIntent(item))
      || (value.stop_intent != null && (!validIntent(value.stop_intent)
        || value.stop_intent.operation !== 'modulator.general.stop'))) throw new Error();
    return { ...value, stop_intent: value.stop_intent || null };
  } catch (_error) { return { ...emptyLedger(), error: 'Historique local illisible : contrôle local requis avant une nouvelle mise en marche.' }; }
}

export function useAcquisitionPanelName(name) {
  const control = useContext(Context);
  return `${name} · ${control?.view?.source_selected && control?.fresh ? 'commandes supervisées' : 'lecture seule'}`;
}

export function useAcquisitionConnection() {
  const control = useContext(Context);
  return { view: control?.view, fresh: control?.fresh === true };
}

export function useSupervisionVICommand(operation, name) {
  const control = useContext(Context);
  const view = control?.view;
  if (view?.source_mode !== 'LABVIEW_VI' || !control.fresh || control.pending || !currentNative(view)
    || !hasCommandAccess(view) || !control.permitted(operation) || view.capabilities?.[operation]?.enabled !== true) return null;
  return () => control.choose(operation, name, null, true);
}

export function useSupervisionVISequence() {
  const control = useContext(Context);
  return control?.supervisionSequence;
}

export function AcquisitionCommand({ operation, name, value = null, className, children, title, ...buttonMetadata }) {
  const control = useContext(Context);
  const capability = control?.view?.capabilities?.[operation];
  const invalidateValue = control?.invalidateValue;
  useEffect(() => { invalidateValue?.(operation, value); }, [invalidateValue, operation, value]);
  const enabled = !!(operation && capability?.enabled === true && currentNative(control?.view) && hasCommandAccess(control.view)
    && validForView(control?.view, operation, value) && control?.fresh && !control?.pending && control?.permitted(operation));
  const hint = enabled ? (control.view.source_mode === 'LABVIEW_VI'
    ? 'Exécuter via SuperVision LabVIEW.'
    : 'Commande via Tango → Acquisition Python. Confirmation obligatoire.')
    : !validForView(control?.view, operation, value) ? (operation === CIRCULATION_CONFIRMATION
      ? 'Les incidents de refroidissement courants doivent être sélectionnés explicitement.' : operation === 'counter_timing.set'
      ? 'Saisir compteur C10, délai et largeur explicites et valides.' : 'Saisir une consigne HT explicite et finie de 0 à 20 kV.')
      : capability?.reason || 'Commande non connectée';
  return <button {...buttonMetadata} type="button" disabled={!enabled} className={className}
    aria-label={enabled ? name.replace(/ · (commande )?désactivée?$/, '') : name}
    title={title ? `${title} ${hint}` : hint}
    onClick={() => control.choose(operation, name.replace(/ · (commande )?désactivée?$/, ''), value)}>{children}</button>;
}

export default function AcquisitionCommands({ client, children, onVICommand }) {
  const historyNotices = useHistoryAcknowledgments();
  const [view, setView] = useState(null), [fresh, setFresh] = useState(false);
  const [pending, setPending] = useState(false), [confirmation, setConfirmation] = useState(null);
  const [message, setMessage] = useState(''), [failure, setFailure] = useState('');
  const [ledger, setLedger] = useState(readLedger);
  const received = useRef(0), latest = useRef(null), busy = useRef(false), mounted = useRef(true);
  const refreshControl = useRef(null);
  const outstanding = useRef(ledger);
  const selected = useRef(null);
  const supported = typeof client?.controlState === 'function' && typeof client?.command === 'function';
  const saveLedger = useCallback((value) => {
    let stored = value;
    try { window.sessionStorage.setItem(COMMAND_INTENTS_KEY, JSON.stringify(value)); }
    catch (_error) { stored = { ...value, error: 'Historique local non enregistrable : nouvelles mises en marche bloquées.' }; }
    outstanding.current = stored;
    if (mounted.current) setLedger(stored);
    return !stored.error;
  }, []);
  const permitted = (operation) => operation === 'modulator.general.stop' && latest.current?.source_mode !== 'LABVIEW_VI'
    ? !outstanding.current.stop_intent
    : !outstanding.current.error && outstanding.current.intents.length === 0 && !outstanding.current.stop_intent;
  const dismiss = useCallback(() => { selected.current = null; setConfirmation(null); }, []);
  const invalidate = useCallback((reason = changedMessage) => {
    if (selected.current && !selected.current.invalidated) {
      selected.current = { ...selected.current, invalidated: true, invalidationReason: reason };
      setConfirmation(selected.current); setMessage(reason);
    }
  }, []);
  useEffect(() => {
    mounted.current = true;
    if (!supported) return undefined;
    const abort = new AbortController();
    let timer;
    let polling = false;
    let refreshRequested = false;
    const poll = async () => {
      polling = true;
      try {
        const value = await client.controlState(abort.signal);
        if (abort.signal.aborted) return;
        latest.current = value; received.current = performance.now();
        setView(value); setFresh(true); setFailure('');
        const unresolved = outstanding.current.intents;
        const resolved = (intent) => value.commands?.some((receipt) =>
          receipt.command_id === intent.command_id && receipt.session_id === intent.session_id
          && receipt.operation === intent.operation && TERMINAL.has(receipt.outcome)
          && receipt.hardware_acknowledged === false && receipt.automatic_retry === false);
        const reconciled = unresolved.filter((intent) => !resolved(intent));
        const priorStop = outstanding.current.stop_intent;
        const stop = priorStop && resolved(priorStop) ? null : priorStop;
        if (reconciled.length !== unresolved.length || stop !== priorStop) {
          saveLedger({ ...outstanding.current, intents: reconciled, stop_intent: stop });
        }
        const choice = selected.current;
        if (choice && (!currentNative(value) || value.source_mode !== choice.sourceMode || value.session_id !== choice.session_id
          || value.revision !== choice.expected_revision || capabilityKey(value) !== choice.capabilities
          || (choice.operation === CIRCULATION_CONFIRMATION && waterKey(value) !== choice.water_key))) invalidate();
      } catch (error) {
        if (!abort.signal.aborted) {
          setFresh(false); setFailure(error.message || 'Contrôle Python indisponible'); invalidate();
        }
      } finally {
        polling = false;
        if (!abort.signal.aborted) timer = setTimeout(poll, refreshRequested ? 0 : 1000);
        refreshRequested = false;
      }
    };
    refreshControl.current = () => {
      if (polling) refreshRequested = true;
      else { clearTimeout(timer); poll(); }
    };
    poll();
    const age = setInterval(() => {
      if (performance.now() - received.current >= 2000) { setFresh(false); invalidate(); }
    }, 250);
    return () => { mounted.current = false; refreshControl.current = null; abort.abort(); clearTimeout(timer); clearInterval(age); };
  }, [client, supported, invalidate, saveLedger]);
  const choose = (operation, name, value, requireVI = false) => {
    if (busy.current || !fresh || performance.now() - received.current >= 2000
      || (requireVI && latest.current?.source_mode !== 'LABVIEW_VI')
      || !currentNative(latest.current) || !hasCommandAccess(latest.current)
      || !validForView(latest.current, operation, value) || !permitted(operation)
      || latest.current?.capabilities?.[operation]?.enabled !== true
      || (operation === CIRCULATION_CONFIRMATION && !waterSelectionCurrent(latest.current, value))) return;
    const frozenValue = operation === CIRCULATION_CONFIRMATION
      ? Object.freeze({ incident_ids: Object.freeze([...value.incident_ids]) })
      : value !== null && typeof value === 'object' ? Object.freeze({ ...value }) : value;
    const choice = { operation, name, value: frozenValue, sourceMode: latest.current.source_mode, session_id: latest.current.session_id,
      expected_revision: latest.current.revision, capabilities: capabilityKey(latest.current), invalidated: false,
      ...(operation === CIRCULATION_CONFIRMATION ? { water_key: waterKey(latest.current),
        water_candidates: circulationConfirmationCandidates(latest.current) } : {}) };
    if (choice.sourceMode === 'LABVIEW_VI') return execute(choice);
    selected.current = choice;
    setConfirmation(choice);
  };
  const invalidateValue = useCallback((operation, value) => {
    if (selected.current && operation && selected.current.operation === operation
      && !sameCommandValue(operation, selected.current.value, value)) {
      invalidate('Consigne modifiée. Annuler puis confirmer la nouvelle valeur explicitement.');
    }
  }, [invalidate]);
  const execute = async (choice) => {
    if (!choice || busy.current) return;
    const current = latest.current;
    dismiss();
    if (choice.invalidated || !fresh || performance.now() - received.current >= 2000 || !currentNative(current)
      || !hasCommandAccess(current) || !permitted(choice.operation)
      || current?.source_mode !== choice.sourceMode || current?.session_id !== choice.session_id || current?.revision !== choice.expected_revision
      || capabilityKey(current) !== choice.capabilities || !validForView(current, choice.operation, choice.value)
      || current?.capabilities?.[choice.operation]?.enabled !== true
      || (choice.operation === CIRCULATION_CONFIRMATION && (!waterSelectionCurrent(current, choice.value)
        || waterKey(current) !== choice.water_key))) {
      setMessage(changedMessage); return;
    }
    return dispatchChoice(choice, current);
  };
  const dispatchChoice = async (choice, current) => {
    busy.current = true; setPending(true);
    const request = { command_id: id(), session_id: choice.session_id,
      expected_revision: choice.expected_revision, operation: choice.operation, operator_confirmed: true, value: choice.value };
    const protectiveStop = choice.operation === 'modulator.general.stop' && current.source_mode !== 'LABVIEW_VI';
    const savedIntent = current.source_mode === 'LABVIEW_VI' ? { ...request, vi_value: true } : request;
    if (!protectiveStop && outstanding.current.intents.length >= 16) {
      busy.current = false; setPending(false);
      setMessage('Historique local saturé : vérification locale requise. Aucune nouvelle commande envoyée.'); return;
    }
    // One reserved protective-stop slot never discards or grows the normal
    // bounded ledger. A second unresolved stop is not silently replayed.
    const saved = saveLedger(protectiveStop ? { ...outstanding.current, stop_intent: savedIntent }
      : { ...outstanding.current, intents: [...outstanding.current.intents, savedIntent] });
    if (!saved) {
      busy.current = false; setPending(false);
      setMessage('Intention non enregistrée : aucune commande envoyée. Si un arrêt est nécessaire, utiliser la procédure locale qualifiée.'); return;
    }
    if (choice.sourceMode === 'LABVIEW_VI') onVICommand?.();
    try {
      const result = await client.command(request);
      if (result.receipt.outcome !== 'INDETERMINATE') {
        saveLedger(protectiveStop ? { ...outstanding.current, stop_intent: null }
          : { ...outstanding.current, intents: outstanding.current.intents.filter((item) => item.command_id !== request.command_id) });
      }
      if (mounted.current) {
        const { receipt } = result;
        setMessage(needsAttention(receipt)
          ? `${choice.name} : ${receipt.outcome}${receipt.error ? ` · ${receipt.error}` : ''} · vérifier la télémétrie.`
          : '');
      }
      return result.receipt;
    } catch (error) {
      if (mounted.current) setMessage(`${error.message} · Résultat UNKNOWN. Aucun renvoi automatique. Vérifier le journal Acquisition.`);
    } finally {
      busy.current = false;
      if (mounted.current) {
        setPending(false); setFresh(false);
        if (choice.sourceMode === 'LABVIEW_VI') {
          onVICommand?.();
          refreshControl.current?.();
        }
      }
    }
  };
  const supervisionSequence = async (operations, sessionId, checkpoint) => {
    if (busy.current || selected.current) throw new Error('Another SuperVision command is pending.');
    const current = await client.controlState();
    if (operations.some(op => current.capabilities?.[op]?.reason === 'VI_COMMAND_LEDGER_FULL')) {
      throw new Error('SuperVision command history is full (VI_COMMAND_LEDGER_FULL). Ask the operator to start a new bridge session before restoring.');
    }
    if (busy.current || selected.current || current.source_mode !== 'LABVIEW_VI'
      || !currentNative(current) || !hasCommandAccess(current)
      || (sessionId && current.session_id !== sessionId)
      || operations.some(operation => !permitted(operation) || current.capabilities?.[operation]?.enabled !== true
        || !validForView(current, operation, null))) {
      throw new Error('SuperVision commands unavailable or session changed.');
    }
    if (!sessionId) return current.session_id;
    if (operations.length !== 1) throw new Error('One SuperVision command is required.');
    const [operation] = operations;
    checkpoint?.();
    const receipt = await dispatchChoice({ operation, name: operation, sourceMode: current.source_mode, value: null,
      session_id: sessionId, expected_revision: current.revision }, current);
    if (receipt?.outcome !== 'DISPATCHED' || receipt.error) {
      const error = new Error(receipt?.error || 'SuperVision command outcome is unknown. Check the current setpoint.');
      error.uncertain = !receipt || !['REJECTED', 'DISPATCHED'].includes(receipt.outcome);
      error.notSubmitted = receipt?.outcome === 'REJECTED' && receipt.dispatch_attempted === false
        && receipt.operation === operation && receipt.session_id === sessionId
        && ['COMMAND_ADMISSION_BUSY_NOT_SUBMITTED','COMMAND_ADMISSION_EXPIRED_NOT_SUBMITTED',
          'SuperVision lease unavailable before dispatch'].includes(receipt.error);
      throw error;
    }
    return receipt;
  };
  const receipts = view?.commands || [];
  const warnings = receipts.filter(needsAttention);
  const unseenPrior = warnings.filter((item) => {
    const key = historicalCommandKey(item, view?.session_id);
    return key && !historyNotices.seen.includes(key);
  });
  const recent = receipts.find((item) => item.session_id === view?.session_id);
  const recentWarning = recent && needsAttention(recent) ? recent : null;
  const last = warnings.find((item) => !TERMINAL.has(item.outcome))
    || recentWarning || (!recent && unseenPrior[0]);
  const priorLast = historicalCommandKey(last, view?.session_id);
  const ledgerWarning = Boolean(ledger.error || (!pending && (ledger.intents.length > 0 || ledger.stop_intent)));
  const showAlerts = failure || last || historyNotices.error || message || ledgerWarning;
  const waterCandidates = circulationConfirmationCandidates(view);
  const waterValue = { incident_ids: waterCandidates.map((item) => item.incident_id) };
  return <Context.Provider value={{ view, fresh, pending, choose, invalidateValue, permitted, supervisionSequence }}>
    {supported && view?.supervision_access?.unlocked && view?.capabilities?.['magnets.deviated.0.increase']?.reason === 'VI_COMMAND_LEDGER_FULL' &&
      <div role="alert" className="acq-command-status">SuperVision command history full · VI_COMMAND_LEDGER_FULL. Commands blocked until a new bridge session.<HelpLink topic="elyse-ledger" label="Aide" /></div>}
    {supported && showAlerts && <div className="acq-command-status" aria-label="Alertes commandes Acquisition">
      {failure && <span role="alert">{failure}<HelpLink area="elyse" message={failure} label="Aide" /></span>}
      {last && <span>{priorLast ? 'Historique · ancienne session : ' : ''}{last.operation} : {last.outcome}{last.error ? ` · ${last.error}` : ''}
        {last.outcome === 'INDETERMINATE' ? <> · Ne pas renvoyer la commande.<HelpLink topic="elyse-ack" label="Aide" /></>
          : last.error && <HelpLink area="elyse" message={last.error} label="Aide" />}</span>}
      {priorLast && unseenPrior.length > 0 && <button type="button" className="historical-notice-ack"
        aria-label="Marquer les anciennes commandes comme vues"
        title="Masquer les anciens messages sur ce navigateur. Le journal serveur et les résultats d’arrêt sont conservés."
        onClick={() => historyNotices.acknowledge(unseenPrior.map((item) => historicalCommandKey(item, view.session_id)))}>
        OK · anciens messages vus ({unseenPrior.length})</button>}
      {historyNotices.error && <span role="alert" className="historical-notice-error">{historyNotices.error}</span>}
      {message && <span role="status">{message}</span>}
      {ledgerWarning && <span role="alert">{ledger.error || 'Intention non résolue : nouvelles commandes bloquées, sauf Arrêt General autorisé sans arrêt déjà non résolu.'}
        {ledger.intents.map((intent) => ` · ${intent.operation}${describeCommandValue(intent.operation, intent.value) ? ` = ${describeCommandValue(intent.operation, intent.value)}` : ''} · ${intent.command_id}`).join('')}
        {ledger.stop_intent && ` · Arrêt General non résolu : ${ledger.stop_intent.command_id}. Aucun second envoi ; vérifier localement si un arrêt est nécessaire.`}
        {' '}Un historique vide ou un nouveau démarrage du serveur ne vaut pas réconciliation.<HelpLink topic="elyse-ack" label="Aide" /></span>}
    </div>}
    {supported && waterCandidates.length > 0 && <section role="alert" aria-label="Confirmer la circulation physique de l’eau" className="acq-command-status">
      <strong>Vérifier la circulation d’eau maintenant</strong>
      <p>Après passage du vert au rouge, l’eau circule-t-elle physiquement dans les circuits suivants ?</p>
      <ul>{waterCandidates.map((item) => <li key={item.incident_id}>{item.circuit} · échéance serveur {deadlineText(item.deadline_utc)}</li>)}</ul>
      <p>Délai serveur : 120 s. Sans confirmation, l’arrêt supplémentaire reste demandé à l’échéance.</p>
      <AcquisitionCommand operation={CIRCULATION_CONFIRMATION} name="Confirmer la circulation physique de l’eau" value={waterValue}>
        L’eau circule physiquement maintenant…
      </AcquisitionCommand>
      <p>Confirmer uniquement après vérification sur place. Aucun reset ni démarrage. Les règles de la garde VI restent inchangées.</p>
    </section>}
    {children}
    {confirmation && <div className="acq-command-modal"><section role="dialog" aria-modal="true"
      aria-label="Confirmer commande Acquisition"
      onKeyDown={(event) => {
        if (event.key === 'Escape') dismiss();
        if (event.key === 'Tab') {
          const buttons = [...event.currentTarget.querySelectorAll('button:not(:disabled)')];
          const next = (buttons.indexOf(document.activeElement) + (event.shiftKey ? -1 : 1) + buttons.length) % buttons.length;
          event.preventDefault(); buttons[next].focus();
        }
      }}>
      <h2>{confirmation.name}</h2><p>{confirmation.operation === CIRCULATION_CONFIRMATION
        ? 'L’eau circule-t-elle physiquement maintenant dans chacun de ces circuits ?' : 'Exécuter cette commande sur l’équipement réel ?'}</p>
      {confirmation.operation === CIRCULATION_CONFIRMATION && <>
        <ul>{confirmation.water_candidates.map((item) => <li key={item.incident_id}>{item.circuit} · échéance serveur {deadlineText(item.deadline_utc)}</li>)}</ul>
        <p>Oui annule uniquement l’arrêt supplémentaire de 120 s pour ces incidents. Le signal rouge reste affiché. Les règles de la garde VI restent inchangées. Aucun incident futur n’est confirmé.</p>
      </>}
      {confirmation.operation === 'ht_voltage.set' && <p>Consigne confirmée : <strong>{confirmation.value} kV</strong>. Une valeur unique, aucune rampe automatique.</p>}
      {confirmation.operation === 'counter_timing.set' && <p>Réglage confirmé : <strong>{describeCommandValue(confirmation.operation, confirmation.value)}</strong>.
        Le compteur sélectionné sera arrêté, reconfiguré puis redémarré. La commande ne démarre pas un compteur auparavant arrêté.</p>}
      {confirmation.operation === 'modulator.general.start' && <p>{view?.operator_supervised_test
        ? 'General uniquement. Démarrer l’eau séparément, puis vérifier la circulation CANON et SECTION. Aucun autre démarrage automatique.'
        : 'General → démarrage de l’eau → circulation CANON et SECTION confirmée pendant 2 s. Les étapes suivantes restent bloquées sinon.'}</p>}
      {confirmation.invalidated && <p role="alert">{confirmation.invalidationReason}</p>}
      <p>{confirmation.operation === CIRCULATION_CONFIRMATION
        ? 'Cette confirmation est une déclaration de l’opérateur, pas un retour capteur indépendant. Aucun renvoi automatique.'
        : 'Une commande acceptée n’est pas une confirmation physique. Aucun renvoi automatique.'}</p>
      <button data-help="Fermer la confirmation sans envoyer la commande." type="button" autoFocus onClick={dismiss}>Annuler</button>
      <button data-help="Envoyer la commande affichée une seule fois. Vérifier ensuite son résultat dans le journal."
        type="button" disabled={confirmation.invalidated} onClick={() => execute(selected.current)}>{confirmation.operation === CIRCULATION_CONFIRMATION
        ? 'Oui, l’eau circule physiquement maintenant' : 'Confirmer'}</button>
    </section></div>}
  </Context.Provider>;
}
